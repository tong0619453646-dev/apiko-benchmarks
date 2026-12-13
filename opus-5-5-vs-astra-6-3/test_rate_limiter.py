# Hidden 11-assertion verification suite appended to each model's generated RateLimiter module
rl = RateLimiter(2, 10.0)
assert rl.allow("u1", 0.0) is True
assert rl.allow("u1", 4.0) is True
assert rl.allow("u1", 5.0) is False
assert abs(rl.retry_after("u1", 5.0) - 5.0) < 1e-9
assert rl.allow("u1", 10.0) is True  # t=0.0 expired at 10.0
assert rl.allow("u1", 10.0) is False
assert abs(rl.retry_after("u1", 10.0) - 4.0) < 1e-9
assert rl.retry_after("u2", 10.0) == 0.0
assert rl.allow("u2", 10.0) is True
try:
    RateLimiter(0, 1.0)
    assert False, "expected ValueError"
except ValueError:
    pass
try:
    RateLimiter(1, 0.0)
    assert False, "expected ValueError"
except ValueError:
    pass
print("HIDDEN_PASS")
