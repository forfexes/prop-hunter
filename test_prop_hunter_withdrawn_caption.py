import copy
import unittest
from unittest.mock import Mock
import prop_hunter_withdrawn_caption as m


class WithdrawalCaption(unittest.TestCase):
    def setUp(self):
        self.card = dict(chat_id='-1003861013124', message_id=3473, media_type='photo', image_pick={'proof': 'original'},
                         pick_keys=[], combo_ids=['exact'])
        self.ticket = dict(combo_id='exact', result='withdrawn', quote_invalidated=True,
                           settlement_invalidated=True, quote_invalidation_reason='Unbestätigte Gesamtquote', profit=None, stake=0)
        self.history = [dict(cards=[self.card], kombis=[self.ticket], picks=[])]
        self.targets = ['-1003861013124:3473']

    def post(self, **change):
        caption=m.plan(self.history,self.targets)[0][2]
        result={'chat':{'id':-1003861013124},'message_id':3473,'caption':caption}
        result.update(change)
        return Mock(return_value=Mock(ok=True,json=lambda:{'ok':True,'result':result}))

    def test_exact_ack_preserves_all_original_and_financial_fields(self):
        before=copy.deepcopy(self.history)
        post=self.post()
        self.assertEqual(m.apply(self.history,self.targets,'test',post),1)
        self.assertEqual(post.call_args.kwargs['json']['message_id'],3473)
        self.assertIn('/editMessageCaption',post.call_args.args[0])
        self.assertEqual(self.ticket,before[0]['kombis'][0])
        saved=self.card.pop('withdrawal_caption_receipt')
        self.assertEqual(self.history,before)
        self.card['withdrawal_caption_receipt']=saved
        self.assertEqual(m.apply(self.history,self.targets,'test',post),0)
        self.assertEqual(post.call_count,1)

    def test_ack_must_match_chat_message_and_full_caption(self):
        for change in ({'chat':{'id':-1}},{'message_id':1},{'caption':'wrong'}):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                m.apply(self.history,self.targets,'test',self.post(**change))
            self.assertNotIn('withdrawal_caption_receipt',self.card)

    def test_unproven_or_ambiguous_records_never_send(self):
        for key,value in (('result','pending'),('profit',0),('settlement_invalidated',False),
                          ('quote_invalidated',False),('quote_invalidation_reason','')):
            with self.subTest(key=key):
                old=self.ticket[key];self.ticket[key]=value;post=Mock()
                with self.assertRaises(ValueError):m.apply(self.history,self.targets,'test',post)
                post.assert_not_called();self.ticket[key]=old
        self.history[0]['cards'].append(copy.deepcopy(self.card))
        with self.assertRaises(ValueError):m.plan(self.history,self.targets)

    def test_complete_batch_validated_before_first_write(self):
        post=Mock()
        with self.assertRaises(ValueError):m.apply(self.history,self.targets+['-1003861013124:3474'],'test',post)
        post.assert_not_called()

    def test_bound_and_caption_limit(self):
        for targets in ([], self.targets*2, ['*'], ['1:3473']):
            with self.assertRaises(ValueError):m.plan(self.history,targets)
        self.ticket['quote_invalidation_reason']='x'*1025
        with self.assertRaises(ValueError):m.plan(self.history,self.targets)
