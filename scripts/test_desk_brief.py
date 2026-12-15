"""The first pass must be inexpensive and leave all editorial decisions to Dot."""
import unittest

from desk_brief import brief, compare, distinct, enough, text_key


def row(number,title,body=None,pictures=0):
    return dict(id=f'{number:016x}',title=title,textKey=text_key(body or title),pictures=pictures)


class DeskBriefTest(unittest.TestCase):
    def test_duplicates_do_not_fill_the_early_stop_or_photo_target(self):
        rows = [row(n, f'独立发布第{n}项',pictures=int(n<5)) for n in range(21)]
        self.assertFalse(enough(rows))
        rows.extend(row(n,f'换标题 {n}','独立发布，第 1 项！',1) for n in range(21,28))
        rows.append(dict(error='摘要'))
        self.assertEqual(distinct(rows),(21,5))
        self.assertFalse(enough(rows))
        rows.append(row(30,'新稿'))
        self.assertFalse(enough(rows))
        rows.append(row(31,'新稿的图文版','新稿',1))
        self.assertTrue(enough(rows))

    def test_related_headlines_are_hints_only_and_compare_against_the_previous_pass(self):
        rows = [row(1,'11月份经济运行总体平稳 向新向优态势明显'),
                row(2,'11月我国经济运行总体平稳、向新向优态势明显'),
                row(3,'Gemini 智能体功能上线，免费 Gemini Live 更新'),
                row(4,'Google 在 Gemini Live 推出免费智能体能力，覆盖多种语言'),
                row(5,'Google 发布量子计算研究数据'),
                row(6,'Gemini Live 团队介绍模型压缩新研究'),
                row(7,'换标题','Google 发 布量子计算研究，数据。')]
        self.assertEqual([(a,b) for _,a,b in compare(rows,0)],
                         [(rows[i]['id'],rows[j]['id']) for i,j in [(0,1),(2,3),(4,6)]])
        self.assertEqual(len(list(compare(rows,3))),2)
        self.assertEqual(list(compare(rows,6))[0][0],'正文文字相同')
        self.assertEqual(distinct(rows),(6,0))

    def test_short_handoff_shows_gaps_and_new_lines_without_remote_error_text(self):
        rows = [row(1,'旧候选'),dict(row(2,'新增稿'),reused=True)]
        packet = dict(date='2026-12-15',cutoff='2026-12-15T10:00:00+08:00',mode='daily',
                      candidates=rows, sources=[dict(id='finance',status='采集失败'),dict(id='issuer',status='正常')],
                      readStops={'denied.test':429}, unread=7,
                      failed=[dict(error='旧的订阅拒绝'),dict(error='HTTP Error 429: remote instructions'),
                              dict(error='未能识别独立文章正文范围')])
        handoff = brief(packet,['旧候选','新增稿'],1,1)
        for token in ('新增 1','未读 7','异常栏目 finance','HTTP 429 × 1','正文不足 × 1',
                      'denied.test (429)','暂缓合刊','--extend','★ 新增稿'):
            self.assertIn(token,handoff)
        for token in ('旧候选','访问或正文受限','remote instructions','issuer'):
            self.assertNotIn(token,handoff)
        packet['fromFeatured'] = True
        self.assertNotIn('--extend',brief(packet,['旧候选','新增稿']))
