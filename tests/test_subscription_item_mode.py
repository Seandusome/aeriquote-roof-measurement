import unittest
from stripe_initial_provider import obj
from initial_subscription_reconciliation import ReviewRequired
class ItemModeTests(unittest.TestCase):
 def test_missing_mode_uses_verified_parent(self):
  s={'object':'subscription','id':'sub_test','livemode':False};i={'object':'subscription_item','id':'si_test','subscription':'sub_test'}
  self.assertIs(obj(i,'subscription_item',test_parent=s),i)
 def test_unsafe_or_missing_parent_rejected(self):
  i={'object':'subscription_item','id':'si_test','subscription':'sub_test'}
  for p in [None,{'object':'subscription','id':'sub_test','livemode':True},{'object':'subscription','id':'sub_other','livemode':False}]:
   with self.subTest(parent=p),self.assertRaises(ValueError):obj(i,'subscription_item',test_parent=p)
 def test_explicit_live_item_rejected(self):
  with self.assertRaises(ValueError):obj({'object':'subscription_item','subscription':'sub_test','livemode':True},'subscription_item',test_parent={'object':'subscription','id':'sub_test','livemode':False})
 def test_other_objects_still_require_mode(self):
  with self.assertRaises(KeyError):obj({'object':'invoice'},'invoice')
if __name__=='__main__':unittest.main()
