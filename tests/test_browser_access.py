import pytest

from rexs import browser_access


@pytest.mark.parametrize(
    ('status', 'headers', 'body', 'state', 'delay'),
    [
        (403, {}, '', 'blocked', 300),
        (401, {}, '', 'blocked', 300),
        (200, {'cf-mitigated': 'challenge'}, '<html></html>', 'blocked', 300),
        (429, {'retry-after': '600'}, '', 'rate_limited', 600),
    ],
)
def test_access_cooldown_applies_to_host_across_urls_and_redirects(
    monkeypatch, status, headers, body, state, delay,
):
    monkeypatch.setattr(browser_access, '_cooldowns', {})
    now = [1000]
    monkeypatch.setattr(browser_access.time, 'time', lambda: now[0])
    original = 'https://building.example/'
    final_url = 'https://leasing.example/building/availability'
    failure = browser_access.response_error(status, headers, body)
    browser_access.remember_cooldown(original, {'final_url': final_url, **failure})

    for url in ('https://www.building.example/availability', 'https://leasing.example/another-page'):
        cooldown = browser_access.cooldown_for(url)
        assert cooldown['state'] == state
        assert cooldown['retry_at'] == 1000 + delay
    assert browser_access.cooldown_for('https://unrelated.example/') is None

    now[0] += delay
    assert browser_access.cooldown_for(original) is None
    assert browser_access.cooldown_for(final_url) is None


def test_normal_html_is_readable():
    assert browser_access.response_error(200, {'server': 'cloudflare'}, '<html></html>') is None


def test_normal_page_with_captcha_script_is_not_a_challenge():
    html = '<script src="https://captcha-delivery.com/tag.js"></script><h1>Available apartments</h1>'
    assert browser_access.response_error(200, {}, html) is None


def test_challenge_frame_with_security_message_is_blocked():
    html = '<iframe src="https://geo.captcha-delivery.com/check"></iframe><p>Verify you are human</p>'
    assert browser_access.response_error(200, {}, html)['state'] == 'blocked'
