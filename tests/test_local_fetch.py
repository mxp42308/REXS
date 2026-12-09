from rexs.local_fetch import _html_to_text
from rexs.page_fetch import backend_name


def test_html_to_text_keeps_prices_and_beds():
    html = '''
    <html><body>
      <h2>Plan A</h2>
      <div>1 Bedroom</div>
      <p>$2,450</p>
      <script>ignore()</script>
    </body></html>
    '''
    text = _html_to_text(html)
    assert '1 Bedroom' in text
    assert '$2,450' in text
    assert 'ignore()' not in text


def test_default_backend_is_local(monkeypatch):
    monkeypatch.delenv('INVENTORY_BACKEND', raising=False)
    assert backend_name() == 'local'
    monkeypatch.setenv('INVENTORY_BACKEND', 'tinyfish')
    assert backend_name() == 'tinyfish'
