"""How long one wait of a product scenario may take in real time.

The bounds only end a hang: a wait returns as soon as its condition holds, so a generous bound costs a passing test nothing.
A short one fails on a loaded host, where a step over real processes takes many times longer than on an idle one.
"""

#: seconds one wait of a scenario may take
WAIT = 60
