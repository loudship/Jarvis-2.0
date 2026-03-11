import sys
import unittest

loader = unittest.defaultTestLoader
suite = loader.discover(r'C:\Jarvis\tests', pattern='test_*.py')
runner = unittest.TextTestRunner(verbosity=2)
result = runner.run(suite)
sys.exit(0 if result.wasSuccessful() else 1)
