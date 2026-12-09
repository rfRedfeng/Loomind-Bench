"""File-only checks and static packaging; never initializes SQLite implicitly."""
from __future__ import annotations
import re
import jsonschema
from loomind_bench.core.component_registry import ComponentRegistry
from loomind_bench.core import regions as region_layout


def pointer(data, path):
    if path == '':
        return data
    if not path.startswith('/') or re.search(r'~(?![01])', path):
        raise ValueError('invalid JSON Pointer: '+path)
    for segment in path[1:].split('/'):
        key = segment.replace('~1','/').replace('~0','~')
        data = data[int(key)] if isinstance(data,list) and re.fullmatch(r'0|[1-9][0-9]*',key) else data[key]
    return data


def inspect_page(rec, data, layout, components_dir):
    jsonschema.Draft202012Validator.check_schema(rec['schema'])
    jsonschema.validate(data, rec['schema'])

    # 布局可能是区域结构，也可能还是旧的平数组。两种都要能校验。
    for bp in ('desktop', 'mobile'):
        regions = region_layout.normalize({bp: layout.get(bp)})[bp]
        problems = region_layout.check_regions(rec['components'], regions, bp)
        if problems:
            raise ValueError('%s 布局不合法：%s' % (bp, region_layout.format_problems(problems)))

    # 组件 schema 从注册表拿，不再写死一张类型表——那张表一旦漏了某个类型，
    # 绑定的数据就会被拿去和错误的 schema 比对。
    registry = ComponentRegistry(components_dir=components_dir)
    from loomind_bench.core.page_editor import effective_components
    effective_components(rec['components'], registry)
    declare = registry.declared_inputs()
    bindings = rec.get('bindings') or {}

    for instance in rec['components']:
        cid = instance.get('id')
        ctype = instance.get('type')
        entry = registry.get(ctype)
        if entry is None:
            raise ValueError('组件类型没有注册：%s' % ctype)
        if entry.get('source') == 'custom':
            folder = components_dir / ctype
            if not (folder / 'index.js').exists():
                raise ValueError('自定义组件 %s 缺少编译产物 index.js' % ctype)

        for input_name, path in (bindings.get(cid) or {}).items():
            try:
                bound = pointer(data, path)
            except (KeyError, IndexError, ValueError):
                raise ValueError('%s.%s 指向的路径不存在：%s' % (cid, input_name, path))
            schema = declare.get(ctype, {}).get(input_name)
            if schema:
                jsonschema.validate(bound, schema)


def static_build(workspace, out, selected=None, snapshots=None):
    from loomind_bench.page_system.static_export import static_build as build
    return build(workspace, out, selected=selected, snapshots=snapshots)
