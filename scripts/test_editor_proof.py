from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from editor_proof import figures, normalize, write_proof


class ProofTests(TestCase):
    def check_one(self, words, source):
        marks = list(figures(words,'',[dict(kind='paragraph',text=source)]))
        self.assertEqual(len(marks),1)
        return marks[0]

    def test_distinguish_month_unit_basis_and_direction(self):
        for words,source in [('10月增长0.4%','11月份商品零售增长0.4%。'),
                             ('前11月增幅为3.4%','11月增幅为3.4%'),
                             ('同比下跌2.6%','环比下降2.6%'),
                             ('同比上升2.6%','同比下降2.6%')]:
            item = self.check_one(words,source)
            self.assertIn('另核',item['check'])
            self.assertEqual(item['locations'][0]['block'],'[1]')
        self.assertIn('百分点',self.check_one('增幅为5%','增速提高5个百分点')['check'])
        self.assertNotIn('check',self.check_one('前11月同比下降3.0%','1—11月份，行业同比下降3%'))
        self.assertNotIn('check',self.check_one('环比增长0.31%','分项比上月增长0.31％'))

    def test_tables_are_hints_and_the_sign_is_never_hidden(self):
        blocks = [{'kind':'paragraph','text':'价格表'},dict(kind='table',rows=[['项目','%'],['示例','-2.60']])]
        warning = next(figures('价格上涨2.6%','',blocks))
        self.assertIn('表头',warning['check'])
        self.assertIn('-2.60',warning['locations'][0]['quote'])
        self.assertEqual(warning['locations'][0]['block'],'[2]表第2行')

    def test_rounding_time_and_separators(self):
        self.assertIn('换算',self.check_one('49 万名用户','490,074 名用户受访')['check'])
        self.assertNotIn('check',self.check_one('11个月','前十一个月'))
        self.assertNotEqual(normalize('11，234人'),'11234人')
        self.assertNotIn('check',self.check_one('23,100 亿元','23100亿元'))
        self.assertIn('未直接定位',self.check_one('同比下降12%','同比下降112%')['check'])
        self.assertEqual(self.check_one('同比增长1.5%','环比增长11.5%')['locations'],[])

    def test_keep_context_and_only_include_this_batches_articles(self):
        cards = [dict(id='new',title='当月概况',summary='11月总额12466亿元，同比增速较10月的0.4%上升。'),
                 dict(id='old',title='旧项目',summary='不应处理')]
        bodies = {'new':dict(originalUrl='https://example.org/doc',
                         bodyBlocks=[dict(kind='list',items=['总额12466亿元'])])}
        with TemporaryDirectory() as folder,patch('socket.socket.connect',side_effect=AssertionError),\
                patch('builtins.print'):
            notes = write_proof(Path(folder),cards,bodies)
            self.assertEqual([n['id'] for n in notes],['new'])
            self.assertNotIn('旧项目',(Path(folder)/'proof.txt').read_text())
            self.assertIn('原图',(Path(folder)/'proof.txt').read_text())
            self.assertEqual((Path(folder)/'proof.json').stat().st_mode & 0o077,0)
            self.assertEqual(notes[0]['markers'][0]['locations'][0]['block'],'[1]列表1')
