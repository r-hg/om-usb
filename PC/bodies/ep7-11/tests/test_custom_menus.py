"""A custom firmware's own menu rows (PC/custom-menus.json)."""
import json,sys,tempfile,unittest
from pathlib import Path
BODY=Path(__file__).resolve().parents[1];sys.path.insert(0,str(BODY/'pc'))
import buttons as b

class Custom(unittest.TestCase):
    def load(self,text):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'custom-menus.json';p.write_text(text if isinstance(text,str) else json.dumps(text),encoding='utf-8');return b.custom(p)
    def test_missing_file_changes_nothing(self):self.assertEqual(({},()),b.custom(Path('no-such-file.json')))
    def test_rows_and_danger(self):self.assertEqual(({80:[12001]},(12002,)),self.load({'rows':{'80':[12001]},'danger':[12002]}))
    def test_refused(self):
        for bad in ({'rows':{'80':[10003]}},{'rows':{'999':[1]}},{'rows':{'80':[0]}},{'rows':{'80':['x']}},{'allow':[1]},'{not json'):
            with self.assertRaises(ValueError):self.load(bad)
    def test_effect(self):
        rows,risk=dict(b.ROWS),b.RISK;new=next(i for i in range(60000,65535) if i not in b.ROWS[80]+list(risk));row=80|1<<8|new<<16
        try:
            self.assertFalse(b.permitted(b.MENU,row,4))              # unknown row: may be passed, not opened
            self.assertTrue(b.permitted(b.MENU,row,7) or b.permitted(b.MENU,row,6))
            b.ROWS[80]=b.ROWS[80]+[new];self.assertTrue(b.permitted(b.MENU,row,4))
            b.RISK=b.RISK+(new,);self.assertFalse(b.permitted(b.MENU,row,4))
        finally:b.ROWS.clear();b.ROWS.update(rows);b.RISK=risk
if __name__=='__main__':unittest.main()
