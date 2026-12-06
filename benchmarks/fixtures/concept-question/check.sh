#!/bin/bash
grep -qi "idempoten" out.txt && grep -Eqi "mismo|igual|same|repet" out.txt
