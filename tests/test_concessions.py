from rexs.concessions import concession_monthly_value, effective_rent, months_free_from_specials


def test_one_and_half_months_off_user_formula():
    # 2450 * 12 = 29400; 29400 - 2450*1.5 = 25725; 25725/12 = 2143.75
    eff, concession = effective_rent(2450, ['1.5 months off'])
    assert months_free_from_specials(['1.5 months off']) == 1.5
    assert eff == 2143.75
    assert concession == 306.25


def test_weeks_free_effective_rent():
    specials = ['6 weeks free on 12-month leases']
    monthly = concession_monthly_value(specials, rent_min=2400, term_months=12)
    assert monthly > 200
    eff, _ = effective_rent(2400, specials)
    assert abs(eff - (2400 - 2400 * (6 / 4.345) / 12)) < 0.02


def test_one_month_free():
    eff, concession = effective_rent(3000, ['1 month free'])
    assert concession == 250.0
    assert eff == 2750.0
