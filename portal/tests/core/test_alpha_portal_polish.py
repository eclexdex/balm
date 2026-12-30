"""Portable portal-polish regressions; not a freeze of unrelated application code."""
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]

class Shell(HTMLParser):
    def __init__(self, text):
        super().__init__(); self.tags=[]; self.feed(text)
    def handle_starttag(self, tag, attrs):
        self.tags.append((tag,dict(attrs)))

def test_polish_is_mounted_after_protected_kit_and_keeps_module_entry():
    shell=Shell((ROOT/'static/shell/app.html').read_text())
    styles=[a['href'] for t,a in shell.tags if t=='link' and a.get('rel')=='stylesheet']
    # Keep the protected order and explicitly pin the two shell sheets after it.
    assert styles==['/static/kit/v4.css','/static/kit/balm.css','/static/kit/alpha-polish.css',
                    '/static/shell/navigator.css','/static/shell/enhanced.css']
    assert all((ROOT / f.lstrip('/')).is_file() for f in styles)
    assert [(t,a) for t,a in shell.tags if t=='script']==[('script',{'type':'module','src':'/static/shell/app.js'})]

def test_original_root_ids_skip_link_and_named_landmarks_remain():
    shell=Shell((ROOT/'static/shell/app.html').read_text())
    roots={a['id']:(t,a) for t,a in shell.tags if 'id' in a}
    # E12 (2026-11-09): the rail and its scrim join the original roots.
    assert set(roots)=={'app-root','topbar','session-slot','rail','rail-scrim','view'}
    assert roots['rail'][0]=='nav' and roots['rail'][1]['aria-label']=='Your cards'
    assert roots['rail-scrim'][1].get('hidden') is None and 'hidden' in roots['rail-scrim'][1]
    assert roots['view'][0]=='main' and roots['view'][1]['tabindex']=='-1'
    assert roots['view'][1]['aria-label']=='BALM workspace'
    assert roots['topbar'][1]['aria-label']=='BALM navigation'
    assert ('a',{'class':'skip','href':'#view'}) in shell.tags

def test_supplied_artwork_and_protected_v4_and_mark_stay_exact():
    expected={'static/kit/v4.css': '2226895eef773b8be08308364d22244c34332ef727f3cd688091edeb521661b3', 'static/kit/mark.svg': 'f6d3114787aed1ebabdfffcdcf779fa58bbe13c2ff499ceaf00a993eb4d32fd5', 'static/brand/brand-hero.png': '4f3d712a4445531b109d4e4a9bcaaf2e9cd9301090a787207f3111df6514655f'}
    for rel,h in expected.items():
        assert sha256((ROOT/rel).read_bytes()).hexdigest()==h,rel

def test_new_layer_is_scoped_without_hidden_content_or_new_state_colors():
    css=(ROOT/'static/kit/alpha-polish.css').read_text()
    assert ':root' not in css
    assert not re.search(r'--[\w-]+\s*:',css)
    assert not re.search(r'#[0-9a-fA-F]{3,8}\b|(?:oklch|rgb|hsl)\(',css)
    assert not re.search(r'@import|https?://|url\(|@keyframes|animation\s*:',css)
    assert not re.search(r'\b(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0)\b',css)
    assert not re.search(r'pointer-events|\border\s*:|\.pass\b|\.fail\b|\.hold\b|\.run\b',css)

def test_scroll_and_keyboard_targets_and_wrapping_have_real_styles():
    css=(ROOT/'static/kit/alpha-polish.css').read_text()
    for value in ('#topbar .menu-pop','#view .editbar','#view .home-cards .tile-edit .btn',
                  '#topbar .menu-pop a','#view .home-cards .rows .r',
                  'max-height: calc(100dvh - var(--top-h) - 20px)','overflow-y: auto',
                  'min-height: 44px','overflow-wrap: anywhere','scrollbar-gutter: stable','position: static'):
        assert value in css

def test_polish_layer_is_explicit_reviewed_release_member():
    lines=(ROOT/'deploy/release-paths.txt').read_text().splitlines()
    assert lines.count('static/kit/alpha-polish.css')==1