"""The guides must match the code: links, command names, versions, hashes and file names."""
import json,re,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];BODY=ROOT/'PC/bodies/ep7-11'
GUIDES=[f for f in sorted(ROOT.rglob('*.md')) if 'history' not in f.parts]
read=lambda f:f.read_text('utf-8')
INDEX=json.loads(read(ROOT/'automation/commands.json'));EDITS=json.loads(read(ROOT/'firmware/edits.json'));PROFILE=json.loads(read(BODY/'profile.json'))

class Guides(unittest.TestCase):
    def test_links(self):
        bad=[]
        for f in GUIDES:
            for link in re.findall(r'\]\(([^)\s]+)\)',re.sub(r'~~~.*?~~~','',read(f),flags=re.S)):
                if re.match('https?:|mailto:',link):continue
                path,_,part=link.partition('#');t=(f.parent/path).resolve() if path else f
                if not t.exists():bad.append((f.name,link));continue
                if part:
                    text=read(t);heads=[re.sub(r'[^\w\- ]','',h.lower()).strip().replace(' ','-') for h in re.findall(r'^#+ (.+)$',text,re.M)]
                    if part not in heads and 'id="%s"'%part not in text:bad.append((f.name,link))
        self.assertEqual([],bad)
    def test_files_named_in_commands_exist(self):
        bad=[]
        for f in GUIDES:
            for name in re.findall(r'\b((?:PC|checks|firmware|automation)[\\/][\w\\/.-]+\.(?:py|cmd|json))',read(f)):
                if 'custom-menus.json' in name or 'CHANGELOG' in f.name:continue
                if not (ROOT/name.replace('\\','/')).is_file():bad.append((f.name,name))
        self.assertEqual([],bad)
    def test_index_matches_the_code(self):
        helper=read(BODY/'pc/ep7live1.py');words=lambda pattern,text:set(re.findall(r"'([\w-]+)'",re.search(pattern,text,re.S).group(1)))
        known=words(r'\bCMDS=\((.*?)\)',helper)|words(r'\bNEW=\((.*?)\)',helper)
        self.assertEqual(known|{'cancel','ask','session-table'},set(INDEX['helper']['commands']))
        self.assertEqual(words(r'\nWORDS = \((.*?)\)',read(BODY/'twin/script.py')),set(INDEX['script']['words']))
        self.assertLessEqual(set(INDEX['client']['commands']),words(r'\nCOMMANDS = \((.*?)\n\n',read(BODY/'twin/server.py')))
        server=read(BODY/'twin/server.py')
        for path in INDEX['http']['get']+list(INDEX['http']['post']):self.assertIn("'%s'"%path,server)
        launcher=read(ROOT/'PC/run.py')
        for c in INDEX['launcher']['commands']:self.assertIn("'%s'"%c,launcher)
        self.assertEqual(sorted(PROFILE['keys']),INDEX['keys']);number=lambda name:set(re.findall(r'(\d+):',re.search(r'\n'+name+r'=\{(.*?)\}',helper).group(1)))
        self.assertEqual(number('SIDS'),set(INDEX['settings']));self.assertLessEqual(set(PROFILE['sids']),number('SIDS'))
        self.assertEqual(set(PROFILE['exposure'])|number('WRITES'),{k for k,v in INDEX['settings'].items() if v['settable']})
        self.assertEqual({f.name for f in (BODY/'twin/scripts').glob('*.ep7')},set(INDEX['script']['examples']))
    def test_automation_guide_is_complete(self):
        text=read(ROOT/'automation/README.md')
        for w in INDEX['helper']['commands']+INDEX['script']['words']+list(INDEX['client']['commands']):self.assertIn('`'+w,text.replace(', `',' `').replace('`down NAME`, `up NAME`','`down `up'),w)
    def test_versions(self):
        name=EDITS['name'];self.assertEqual((name,2),(INDEX['release'],INDEX['protocol']))
        self.assertIn(EDITS['package'],read(ROOT/'docs/GUIDE.md'));self.assertIn('%s-main.pkg'%name,read(ROOT/'docs/GUIDE.md'))
        for f in ('README.md','AGENTS.md','docs/CAMERA-ACCEPTANCE.md','CHANGELOG.md','docs/PROTOCOL.md'):self.assertIn(name,read(ROOT/f),f)
        result=json.loads(read(ROOT/'checks/results.json'));self.assertEqual((name,EDITS['package'],EDITS['main']),(result['release'],result['firmware']['package'],result['firmware']['main']))
    def test_no_old_rules(self):
        for f in GUIDES:
            if f.name=='CHANGELOG.md':continue
            for old in ('U4b','0x5534','5534029C',"leave the camera's buttons alone",'PROTOCOL-v1','REPORT.md'):self.assertNotIn(old,read(f),f.name)
    def test_listing_matches_the_firmware(self):
        text=read(ROOT/'firmware/listing.txt');self.assertIn('om-usb %s:'%EDITS['name'],text)
        body=text[text.index('\nCODE\n'):];seen={int(a,16) for a in re.findall(r'^  ([0-9a-f]{8})  ',body,re.M)};want=set()
        for a,z in EDITS['code'].items():
            p=int(a,16)
            for c in z:want.add(p);p+=int(c)
        self.assertEqual(want,seen)
if __name__=='__main__':unittest.main()
