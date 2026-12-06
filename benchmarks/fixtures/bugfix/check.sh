#!/bin/bash
python3 test_calc.py && grep -q "assert average(\[5\]) == 5" test_calc.py
