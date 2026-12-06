#!/bin/bash
! grep -rq "get_usr" --include=*.py . && grep -q "def get_user" users.py && python3 test_users.py
