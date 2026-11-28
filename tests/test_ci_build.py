"""Transport retries must preserve the command and never hide failed tests."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

spec=importlib.util.spec_from_file_location('ci_build',Path(__file__).parents[1]/'tools/ci_build.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


class BuildRetryTests(unittest.TestCase):
    def run_cases(self,values):
        runner=mock.Mock(side_effect=[SimpleNamespace(returncode=code,stdout=out) for code,out in values]);sleep=mock.Mock()
        with mock.patch('builtins.print'):
            code=m.build(['--file','Dockerfile','.'],runner=runner,sleep=sleep)
        return code,runner,sleep
    def test_tls_retries_same_command(self):
        code,runner,sleep=self.run_cases([(1,'tls: bad record MAC'),(0,'passed')])
        self.assertEqual(0,code);self.assertEqual(2,runner.call_count)
        self.assertEqual(runner.call_args_list[0],runner.call_args_list[1]);sleep.assert_called_once_with(2)
    def test_test_failure_never_retries(self):
        code,runner,sleep=self.run_cases([(1,'FAILED (failures=1)')]);self.assertEqual(1,code);self.assertEqual(1,runner.call_count);sleep.assert_not_called()
    def test_retry_budget_is_bounded(self):
        code,runner,sleep=self.run_cases([(17,'unexpected EOF')]*4);self.assertEqual(17,code);self.assertEqual(4,runner.call_count);self.assertEqual(3,sleep.call_count)


if __name__=='__main__':unittest.main()
