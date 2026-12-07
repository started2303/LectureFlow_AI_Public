import re
from pathlib import Path
from html.parser import HTMLParser


def test_page_has_unique_ids_and_all_script_targets():
    class Page(HTMLParser):
        def __init__(self):super().__init__();self.ids=[];self.tabs=[];self.panels=[]
        def handle_starttag(self,tag,attrs):
            attrs=dict(attrs)
            if 'id' in attrs:self.ids.append(attrs['id'])
            if attrs.get('role')=='tab':self.tabs.append((attrs['id'],attrs['aria-controls']))
            if attrs.get('role')=='tabpanel':self.panels.append((attrs['aria-labelledby'],attrs['id']))
    page=Page();page.feed(Path('web/workspace.html').read_text(encoding='utf-8'))
    assert len(page.ids)==len(set(page.ids))
    assert set(page.tabs)==set(page.panels) and len(page.tabs)==len(page.panels)==5
    assert [target for _,target in page.tabs[:3]]==['transcript-pane','notes-pane','presentation-pane']
    script=Path('web/app.js').read_text(encoding='utf-8')
    dynamic_ids=re.findall(r"\.id='([\w-]+)'",script)
    for target in re.findall(r"\$\('#([\w-]+)'\)",script):assert target in page.ids+dynamic_ids
