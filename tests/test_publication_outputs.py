import math

import pandas as pd


def test_topcode_sensitivity_uses_pedestrian_fields_directly(load_script):
    analysis = load_script("10_make_publication_outputs.py")
    data = pd.DataFrame(
        {
            "city": ["alpha", "alpha"],
            "women_count": [11, 1],
            "men_count": [1, 3],
            "women_count_topcoded": [True, False],
            "men_count_topcoded": [False, False],
            "collection_day": ["day-1", "day-2"],
        }
    )

    estimates = analysis.compute_topcode_sensitivity(data, ["alpha"])

    assert math.isclose(estimates[11]["alpha"], 12 / 16)
    assert math.isclose(estimates[30]["alpha"], 31 / 35)


def test_topcode_sensitivity_replaces_each_censored_sex_count(load_script):
    analysis = load_script("10_make_publication_outputs.py")
    data = pd.DataFrame(
        {
            "city": ["alpha"],
            "women_count": [11],
            "men_count": [11],
            "women_count_topcoded": [True],
            "men_count_topcoded": [True],
            "collection_day": ["day-1"],
        }
    )

    estimates = analysis.compute_topcode_sensitivity(data, ["alpha"])

    assert math.isclose(estimates[11]["alpha"], 0.5)
    assert math.isclose(estimates[30]["alpha"], 0.5)


def test_manuscript_uses_table_diagnostics(load_script):
    analysis = load_script("10_make_publication_outputs.py")
    ms = (analysis.TABS.parent / "ms" / "ms.tex").read_text()
    macros = (analysis.TABS / "results_macros.tex").read_text()
    table = (analysis.TABS / "table1_city_summary.tex").read_text()
    kish = next(line for line in table.splitlines() if "(Kish)" in line).split(" & ")
    for city, value in zip(["Mumbai", "NaviMumbai"], kish[1:3], strict=True):
        assert rf"\{city}EffectiveDays" in ms
        assert rf"\newcommand{{\{city}EffectiveDays}}{{{value}}}" in macros
    for name in analysis.CITY_MACRO_NAMES.values():
        assert rf"\{name}DominantDayShare" in ms
