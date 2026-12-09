import copy
import json
import pytest
from loomind_bench.page_system.theme_store import builtins,read_appearance,save_appearance,validate_package


def test_installed_themes_validate_and_persist_with_conflict(tmp_path):
    path=tmp_path/'theme.json'
    current=read_appearance(path)
    for package in builtins():validate_package(package)
    custom=copy.deepcopy(current['packages'][0]);custom.update(id='custom',name='自定义')
    updated={**current,'active':'custom','mode':'dark','packages':current['packages']+[custom]}
    saved=save_appearance(path,updated)
    assert saved['active']=='custom' and saved['mode']=='dark'
    assert read_appearance(path)==saved
    before=path.read_bytes()
    with pytest.raises(FileExistsError,match='冲突'):save_appearance(path,updated)
    assert path.read_bytes()==before


@pytest.mark.parametrize('change',['color','contrast','background','unknown'])
def test_invalid_theme_cannot_replace_preferences(tmp_path,change):
    path=tmp_path/'theme.json';current=read_appearance(path);package=current['packages'][0]
    if change=='color':package['schemes']['light']['colors']['ink']='red'
    if change=='contrast':package['schemes']['light']['colors']['ink']='#ffffff'
    if change=='background':package['schemes']['light']['background']={'type':'image'}
    if change=='unknown':package['extraCss']='* {display:none}'
    with pytest.raises(Exception):save_appearance(path,current)
    assert not path.exists()


def test_legacy_colors_migrate_without_overwriting_file(tmp_path):
    path=tmp_path/'theme.json';original={'version':1,'colors':{'accent':'#336699'}};path.write_text(json.dumps(original))
    value=read_appearance(path)
    assert value['active']=='legacy'
    assert value['packages'][-1]['schemes']['light']['colors']['accent']=='#336699'
    assert json.loads(path.read_text())==original
