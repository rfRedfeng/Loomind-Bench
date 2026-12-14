"""Shared configuration validation and optimistic concurrency for the page editor.

Only component declarations, bindings and layouts are mutated. Business data is
never part of a configuration transaction.
"""
from __future__ import annotations

import copy
import re
from pathlib import Path

from . import page_bindings, page_txn, regions
from .component_registry import ComponentRegistry


def revision(pages_dir, page_id, state=None):
    state = dict(state if state is not None else page_txn.read_state(pages_dir, page_id))
    # Include packaged defaults in the token, including the first edit of a builtin.
    from .page_runtime import BUILTIN_DIR
    import json
    app_path = pages_dir / page_id / "app.json"
    if app_path.is_file():
        state["app.json"] = json.loads(app_path.read_text(encoding="utf-8"))
    for name in page_txn.FILES:
        source = BUILTIN_DIR / page_id / name
        if state.get(name) is None and source.exists():
            state[name] = json.loads(source.read_text(encoding='utf-8'))
    return page_txn._digest(state)


def effective_components(components, registry):
    result = []
    for raw in components:
        if not isinstance(raw, dict) or not isinstance(raw.get('id'), str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,39}', raw['id']):
            raise ValueError('组件实例 ID 必须以小写字母开头，且不超过 40 字符')
        if not isinstance(raw.get('type'), str):
            raise ValueError('组件类型必须是字符串')
        entry = registry.require(raw['type'])
        c = dict(raw)
        if 'props' in c and not isinstance(c['props'], dict):
            raise ValueError('%s props 必须是对象' % c['id'])
        import jsonschema
        props_schema = entry.get('propsSchema')
        if props_schema is None:
            properties = {}
            for name, field in entry.get('configFields', {}).items():
                kind = field.get('type', 'string')
                prop = {} if kind == 'json' else {'type': kind}
                if field.get('options'):
                    prop['enum'] = field['options']
                properties[name] = prop
            props_schema = {'type': 'object', 'properties': properties, 'additionalProperties': False}
        try:
            jsonschema.Draft202012Validator.check_schema(props_schema)
            jsonschema.validate(c.get('props', {}), props_schema)
        except (jsonschema.ValidationError, jsonschema.SchemaError) as exc:
            raise ValueError('%s props 不符合组件声明：%s' % (c['id'], exc.message)) from exc
        for key in ('minSize', 'maxSize', 'defaultSize'):
            pair = c.get(key)
            if pair is not None and (not isinstance(pair, list) or len(pair) != 2 or any(
                not (key == 'maxSize' and i == 1 and v is None) and (type(v) is not int or v < 1)
                for i, v in enumerate(pair)
            )):
                raise ValueError('%s %s 必须是合法的正整数尺寸' % (c['id'], key))
        rmin, rmax = entry.get('minSize', [1, 1]), entry.get('maxSize', [12, None])
        imin, imax = c.get('minSize', rmin), c.get('maxSize', rmax)
        c['minSize'] = [max(rmin[i], imin[i]) for i in range(2)]
        c['maxSize'] = [min(rmax[0], imax[0], 12), min(rmax[1] or float('inf'), imax[1] or float('inf'))]
        if c['maxSize'][1] == float('inf'):
            c['maxSize'][1] = None
        c['heightModes'] = entry.get('heightModes', ['fixed', 'auto'])
        auto_max = c.get('autoMaxHeight')
        if auto_max is not None and (type(auto_max) is not int or auto_max < 1):
            raise ValueError('%s autoMaxHeight 必须是正整数或 null' % c['id'])
        reg_auto_max = entry.get('autoMaxHeight')
        if reg_auto_max is not None or auto_max is not None:
            resolved_auto = min(reg_auto_max or float('inf'), auto_max or float('inf'))
            c['autoMaxHeight'] = None if resolved_auto == float('inf') else int(resolved_auto)
        default = c.get('defaultSize', entry.get('defaultSize', c['minSize']))
        for i in range(2):
            if c['minSize'][i] > (c['maxSize'][i] or float('inf')):
                raise ValueError('%s 的最小尺寸超过最大尺寸' % c['id'])
            # Existing instances may have smaller historical defaults, but a supplied
            # default cannot bypass the effective constraints.
            if c.get('defaultSize') and not c['minSize'][i] <= default[i] <= (c['maxSize'][i] or float('inf')):
                raise ValueError('%s 的默认尺寸不符合约束' % c['id'])
        result.append(c)
    return result


def validate_config(components, bindings, layout, components_dir, complete=True):
    registry = ComponentRegistry(components_dir=Path(components_dir))
    effective = effective_components(components, registry)
    if len({c['id'] for c in effective}) != len(effective):
        raise ValueError('组件 ID 重复')
    if not isinstance(bindings, dict):
        raise ValueError('bindings 必须是对象')
    for cid, inputs in bindings.items():
        if not isinstance(inputs, dict):
            raise ValueError('%s 的绑定必须是输入与路径的对象' % cid)
        for name, pointer in inputs.items():
            page_bindings._check_path(pointer, 'binding.json', cid, name)
            if re.search(r'~(?![01])', pointer):
                raise ValueError('无效 JSON Pointer：%s' % pointer)
    errors = page_bindings.validate_binding(bindings, components, registry.declared_inputs())
    if errors:
        raise ValueError('；'.join(errors))
    if not isinstance(layout, dict) or not all(isinstance(layout.get(bp), list) for bp in ('desktop', 'mobile')):
        raise ValueError('layout 需要 desktop 和 mobile 两个断点')
    for bp in ('desktop', 'mobile'):
        rs = regions.normalize({bp: layout[bp]})[bp]
        problems = regions.check_regions(effective, rs, bp)
        if complete:
            ids = regions.box_ids(rs)
            missing = {c['id'] for c in effective} - set(ids)
            if missing:
                problems.append({'rule': 'missing-component', 'message': '%s 缺少组件：%s' % (bp, ', '.join(sorted(missing)))})
        if problems:
            raise page_txn.TxnError('invalid_layout', '%s 布局不合法' % bp, problems)
    return effective


def validate_values(components, bindings, data, schema, components_dir):
    """Validate each supplied input; schema-declared absent fields may arrive later."""
    import jsonschema
    registry = ComponentRegistry(components_dir=Path(components_dir))
    for c in components:
        entry = registry.require(c['type'])
        for name, pointer in bindings.get(c['id'], {}).items():
            value, declared, found = data, schema, True
            for part in pointer[1:].split('/') if pointer else []:
                key = part.replace('~1', '/').replace('~0', '~')
                declared = (declared.get('properties', {}).get(key) or (declared.get('items') if key.isdigit() else None)) if isinstance(declared, dict) else None
                if isinstance(value, dict) and key in value:
                    value = value[key]
                elif isinstance(value, list) and re.fullmatch(r'0|[1-9][0-9]*', key) and int(key) < len(value):
                    value = value[int(key)]
                else:
                    found, value = False, None
            if not found:
                if declared is None:
                    raise ValueError('%s.%s 绑定路径不存在：%s' % (c['id'], name, pointer))
                continue
            try:
                jsonschema.validate(value, entry.get('inputs', {}).get(name, {}))
            except jsonschema.ValidationError as exc:
                raise ValueError('%s.%s 类型错误：%s' % (c['id'], name, exc.message)) from exc


def validate_protection(page_id, components, bindings, data=None):
    """Enforce trusted built-in slot protection rules (never read from client drafts)."""
    import json
    from .page_runtime import BUILTIN_DIR

    builtin_page = BUILTIN_DIR / page_id / 'page.json'
    if not builtin_page.is_file():
        return
    try:
        raw = json.loads(builtin_page.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return
    protection = raw.get('protection')
    if not isinstance(protection, dict):
        return
    required_slots = protection.get('requiredSlots') or []
    by_id = {c.get('id'): c for c in (components or []) if isinstance(c, dict) and c.get('id')}

    for slot in required_slots:
        sid = slot.get('id')
        comp = by_id.get(sid)
        if comp is None:
            raise page_txn.TxnError(
                'protected_slot',
                f'受保护的功能槽位 {sid!r} 不可被移除',
                {'slot': sid, 'rule': 'missing-protected-slot'},
            )
        allowed_types = slot.get('types') or []
        if allowed_types and comp.get('type') not in allowed_types:
            raise page_txn.TxnError(
                'protected_slot',
                f'受保护槽位 {sid!r} 必须保持为 {allowed_types} 类型',
                {'slot': sid, 'rule': 'invalid-slot-type'},
            )
        comp_bindings = (bindings or {}).get(sid) or {}
        if not comp_bindings and isinstance(comp.get('bind'), str) and comp['bind']:
            comp_bindings = {'data': comp['bind']}
        for input_name, rule in (slot.get('requiredBindings') or {}).items():
            pointer = comp_bindings.get(input_name)
            if not pointer:
                raise page_txn.TxnError(
                    'protected_slot',
                    f'受保护槽位 {sid!r} 缺少必需绑定 {input_name!r}',
                    {'slot': sid, 'input': input_name, 'rule': 'missing-protected-binding'},
                )
            allowed_ptrs = rule.get('allowed') or []
            if allowed_ptrs and pointer not in allowed_ptrs:
                raise page_txn.TxnError(
                    'protected_slot',
                    f'受保护槽位 {sid!r} 的输入 {input_name!r} 绑定路径 {pointer!r} 不符合约束 {allowed_ptrs}',
                    {'slot': sid, 'input': input_name, 'pointer': pointer, 'allowed': allowed_ptrs},
                )
            expected_shape = rule.get('shape')
            if expected_shape and data is not None:
                val = data
                found = True
                for part in pointer[1:].split('/') if pointer else []:
                    key = part.replace('~1', '/').replace('~0', '~')
                    if isinstance(val, dict) and key in val:
                        val = val[key]
                    elif isinstance(val, list) and key.isdigit() and int(key) < len(val):
                        val = val[int(key)]
                    else:
                        found = False
                        break
                if found:
                    if expected_shape == 'array' and not isinstance(val, list):
                        raise page_txn.TxnError('protected_slot', f'槽位 {sid!r} 期望数组数据形态', {'slot': sid})
                    if expected_shape == 'object' and not isinstance(val, dict):
                        raise page_txn.TxnError('protected_slot', f'槽位 {sid!r} 期望对象数据形态', {'slot': sid})


def save_edit(pages_dir, page_id, body, read_data):
    """Apply the editor's complete draft under the shared page lock."""
    import json
    from .page_components import _builtin_path
    from .page_runtime import definitions
    from .page_files import ID_RE

    pages_dir = Path(pages_dir)
    if not ID_RE.fullmatch(page_id):
        raise page_txn.TxnError('not_found', '无效页面 ID')
    if (pages_dir / page_id / 'app.json').exists():
        raise page_txn.TxnError('app_managed', '该页面由 app.json 管理，请通过 Builder 预览并发布修改')
    components, bindings, layout = body.get('components'), body.get('bindings'), body.get('layout')
    if not isinstance(components, list):
        raise ValueError('components 必须是数组')
    expected = body.get('revision')
    if not isinstance(expected, str):
        raise ValueError('保存面板必须提供读取的配置 revision')
    committed = {}

    def validate(state):
        validate_config(components, bindings, layout, pages_dir.parent / 'components')
        data, schema = read_data()
        validate_values(components, bindings, data, schema, pages_dir.parent / 'components')
        validate_protection(page_id, components, bindings, data)

    def update(current):
        from .page_runtime import BUILTIN_DIR
        actual = revision(pages_dir, page_id, current)
        if actual != expected:
            raise page_txn.TxnError('conflict', '配置版本冲突：面板已被其他窗口或 Agent 修改。请导出当前草稿，重新读取后再保存。')

        builtin_dir = BUILTIN_DIR / page_id
        page = current.get('page.json')
        if page is None:
            target = _builtin_path(page_id)
            if target is None:
                rec = next((r for r in definitions(pages_dir) if r['id'] == page_id), None)
                target = Path(rec['path']) if rec else None
            if target is None:
                raise page_txn.TxnError('not_found', '页面不存在')
            page = json.loads(target.read_text(encoding='utf-8'))

        base_bindings = current.get('binding.json')
        if base_bindings is None:
            bpath = builtin_dir / page_bindings.BINDING_FILE
            base_bindings = dict(page_bindings.load_binding(bpath)) if bpath.exists() else {}
            for comp in page.get('components') or []:
                if isinstance(comp, dict) and isinstance(comp.get('bind'), str) and comp['bind']:
                    base_bindings.setdefault(comp['id'], {'data': comp['bind']})

        base_layout = current.get('layout.json')
        if base_layout is None:
            lpath = builtin_dir / 'layout.json'
            base_layout = json.loads(lpath.read_text(encoding='utf-8')) if lpath.exists() else {}

        clean = [dict(c) if isinstance(c, dict) else c for c in components]
        for c in clean:
            if isinstance(c, dict):
                c.pop('bind', None)
        base_clean = [dict(c) if isinstance(c, dict) else c for c in (page.get('components') or [])]
        for c in base_clean:
            if isinstance(c, dict):
                c.pop('bind', None)

        clean_bindings = dict(bindings or {})
        norm_base_layout = {k: v for k, v in regions.normalize(base_layout).items() if k in ('desktop', 'mobile')}
        norm_new_layout = {k: v for k, v in regions.normalize(layout or {}).items() if k in ('desktop', 'mobile')}

        components_changed = clean != base_clean
        bindings_changed = clean_bindings != base_bindings
        layout_changed = norm_new_layout != norm_base_layout

        new_page = (
            dict(page, components=clean) if components_changed
            else (current.get('page.json'))
        )
        new_binding = (
            clean_bindings if bindings_changed
            else (current.get('binding.json'))
        )

        old_layout = current.get('layout.json')
        if not layout_changed and old_layout is not None:
            new_layout = old_layout
        elif not layout_changed and old_layout is None:
            new_layout = None
        else:
            version = str(int((old_layout or {}).get('revision') or 0) + 1)
            payload = dict(layout or {}, revision=version)
            if old_layout is None and 'basedOn' not in payload and (builtin_dir / 'layout.json').exists():
                payload['basedOn'] = str(base_layout.get('revision', 0))
            elif old_layout is not None and 'basedOn' in old_layout and 'basedOn' not in payload:
                payload['basedOn'] = old_layout['basedOn']
            new_layout = regions.flatten(regions.normalize(payload))

        new_state = {
            'page.json': new_page,
            'binding.json': new_binding,
            'layout.json': new_layout,
        }
        committed['revision'] = revision(pages_dir, page_id, new_state)
        return new_state

    result = page_txn.mutate(pages_dir, page_id, update, validate)
    return dict(result, components=len(components), config_revision=committed['revision'])
