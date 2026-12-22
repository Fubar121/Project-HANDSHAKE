"""HS-033: synthetic semantic workflow tests; no real computer clicks."""
import unittest
from unittest.mock import Mock
from calculator_semantic import plan,execute,validate_keys,KEYS

BOUNDS=(0,0,1000,1000)
def mapping(p):
    return {k:(10+i*20,20,20+i*20,30) for i,k in enumerate(dict.fromkeys(p["steps"]))}


class SemanticTests(unittest.TestCase):
    def test_plan(self):
        p=plan(127,"multiply",36)
        self.assertEqual(p["expected_result"],4572)
        self.assertEqual(p["labels"],["C","1","2","7","×","3","6","="])
        self.assertFalse(p["execution_authorized"])

    def test_invalid(self):
        for args in ((1,"shell",2),(10000,"add",1),(True,"add",1),
                     (7,"divide",0),(7,"divide",2),(-1,"add",2)):
            with self.assertRaises(RuntimeError): plan(*args)

    def test_valid_operation(self):
        p=plan(7,"add",5)
        m=mapping(p); moved=[];clicked=[]
        result=execute(p,lambda:None,lambda:m,moved.append,clicked.append,Mock(),wait=lambda _:None)
        self.assertEqual(result["steps_dispatched"],5)
        self.assertEqual(moved,clicked)
        self.assertFalse(result["actual_result_verified"])
        self.assertEqual(result["expected_result"],12)

    def test_missing_key_before_action(self):
        p=plan(7,"add",5)
        m=mapping(p); del m["equalButton"]
        click=Mock()
        with self.assertRaises(RuntimeError):
            execute(p,lambda:None,lambda:m,Mock(),click,Mock())
        click.assert_not_called()

    def test_geometry_changed_before_click(self):
        p=plan(7,"add",5); m=mapping(p)
        shifted=dict(m);shifted["clearButton"]=(11,20,21,30)
        keys=Mock(side_effect=[m,m,shifted]);click=Mock()
        with self.assertRaisesRegex(RuntimeError,"moved"):
            execute(p,lambda:None,keys,Mock(),click,Mock())
        click.assert_not_called()

    def test_revocation_before_click(self):
        p=plan(7,"add",5);m=mapping(p);click=Mock()
        checkpoint=Mock(side_effect=[None,None,None,RuntimeError("revoked")])
        with self.assertRaisesRegex(RuntimeError,"revoked"):
            execute(p,checkpoint,lambda:m,Mock(),click,Mock())
        click.assert_not_called()

    def test_tampered_plan_denied(self):
        p=plan(7,"add",5);p["steps"].append("clearButton")
        with self.assertRaises(RuntimeError):
            execute(p,Mock(),Mock(),Mock(),Mock(),Mock())

    def test_worker_payload(self):
        valid={"automation_id":"num7Button","key":"7","bounds":[10,20,30,40]}
        self.assertEqual(validate_keys({"buttons":[valid]},BOUNDS)["num7Button"],(10,20,30,40))
        for bad in ([valid,valid],[{**valid,"key":"8"}],[{**valid,"bounds":[0,0,2000,10]}]):
            with self.assertRaises(RuntimeError): validate_keys({"buttons":bad},BOUNDS)

if __name__=="__main__":
    print("HS-033 | Semantic Calculator workflow",flush=True)
    unittest.main(verbosity=2)
