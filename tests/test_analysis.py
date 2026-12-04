import os
import pathlib

import pandas as pd
import pytest
from code_and_data_for_tests.funcs_for_test import (
    GpTestData,
    ModelResultsTestData,
    PartnerDataTest,
    PFInputDataTest,
)

from tgftools.analysis import Analysis, PortfolioProjection
from tgftools.database import Database
from tgftools.filehandler import NonTgfFunding, Parameters, RegionInformation, TgfFunding
from tgftools.utils import open_file

path_to_data_for_tests = (
    pathlib.Path(os.path.dirname(__file__)) / "code_and_data_for_tests"
)


@pytest.fixture
def database():
    return Database(
        model_results=ModelResultsTestData(
            path_to_data_for_tests / "model_results.csv"
        ),
        gp=GpTestData(
            fixed_gp=path_to_data_for_tests / "gp.csv",
            model_results=None,
            partner_data=None,
        ),
        partner_data=PartnerDataTest(path_to_data_for_tests / "partner_data.csv"),
        pf_input_data=PFInputDataTest(path_to_data_for_tests / "pf.csv"),
    )


def build_analysis(database, parameters):
    return Analysis(
        database=database,
        tgf_funding=TgfFunding(path_to_data_for_tests / "tgf_funding.csv"),
        non_tgf_funding=NonTgfFunding(path_to_data_for_tests / "non_tgf_funding.csv"),
        parameters=parameters,
    )


@pytest.fixture
def analysis(database):
    return build_analysis(database, Parameters(path_to_data_for_tests / "parameters.toml"))


def test_analysis_approach_a(analysis):
    rtn = analysis.portfolio_projection_approach_a()
    assert isinstance(rtn, PortfolioProjection)


def test_analysis_approach_b(analysis):
    rtn = analysis.portfolio_projection_approach_b()
    assert isinstance(rtn, PortfolioProjection)

def test_analysis_diagnostic_report(analysis, tmp_path):
    """Test that we can run the diagnostic report that compares approach A and B and shows the cost-impact curves"""
    filename_for_report = tmp_path / "diagnostic_report.pdf"

    analysis.make_diagnostic_report(
        filename=filename_for_report,
        plt_show=False,
    )
    assert os.path.exists(filename_for_report)
    # open_file(filename_for_report)


def test_analysis_portfolio_projection_counterfactual(analysis):
    rtn = analysis.portfolio_projection_counterfactual('cf_null')
    assert isinstance(rtn, PortfolioProjection)


def test_dump_to_excel(analysis, tmp_path):
    tmp_file = tmp_path / 'analysis.xlsx'
    analysis.dump_everything_to_xlsx(tmp_file)
    # open_file(tmp_file)



# -- Test suite for the country subsetting features of the Analysis class --

@pytest.fixture
def analysis_for_group(database, tmp_path):
    """Build an analysis from a test TOML file with the requested grouping."""
    original = (path_to_data_for_tests / "parameters.toml").read_text(encoding="utf-8")
    setting = "REGIONAL_SUBSET_OF_COUNTRIES_FOR_OUTPUTS_OF_ANALYSIS_CLASS"

    def make_analysis(group):
        path = tmp_path / f"{group}.toml"
        path.write_text(
            original.replace(f'{setting} = "ALL"', f'{setting} = "{group}"'),
            encoding="utf-8",
        )
        parameters = Parameters(path)
        # Run the real Approach B allocator with a deterministic method.
        parameters.int_store["APPROACH_B_METHODS"] = ["ga_forwards"]
        return build_analysis(database, parameters)

    return make_analysis


@pytest.fixture
def grouped_analyses(database, analysis_for_group, monkeypatch):
    # A and B are modelled. C belongs to the portfolio and has partner data
    # only. D is flagged but sits outside the disease portfolio.
    region_info = RegionInformation()
    region_info.region = pd.DataFrame(
        {"TEST_GROUP": [1, 0, 1, 1]},
        index=pd.Index(["A", "B", "C", "D"], name="ISO3"),
    )
    monkeypatch.setattr("tgftools.analysis.RegionInformation", lambda: region_info)

    # The existing partner fixture covers A. Give B and C distinct baselines
    # so that including B or omitting C would change the scaled portfolio totals.
    partner_a = database.partner_data.df
    database.partner_data.df = pd.concat(
        [
            partner_a,
            (3 * partner_a).rename(index={"A": "B"}, level="country"),
            (2 * partner_a).rename(index={"A": "C"}, level="country"),
        ]
    ).sort_index()
    return analysis_for_group("ALL"), analysis_for_group("TEST_GROUP")


@pytest.mark.parametrize(
    ("projection_method", "args"),
    [
        pytest.param("portfolio_projection_approach_a", (), id="fixed-funding"),
        pytest.param("portfolio_projection_approach_b", (), id="optimised-funding"),
        pytest.param("portfolio_projection_approach_c", (1.0,), id="funding-fraction"),
        pytest.param(
            "portfolio_projection_counterfactual", ("cf_null",), id="counterfactual"
        ),
    ],
)
def test_country_group_projection(grouped_analyses, projection_method, args):
    full, group = grouped_analyses
    assert set(full.country_subset) == {"A", "B", "C"}
    assert set(group.country_subset) == {"A", "C"}

    full_result = getattr(full, projection_method)(*args)
    group_result = getattr(group, projection_method)(*args)
    assert set(full_result.country_results) == {"A", "B"}
    assert set(group_result.country_results) == {"A"}

    # Reporting a group preserves the country-level projections from the
    # full analysis, including the projections under optimised funding.
    full_a = full_result.country_results["A"].model_projection
    group_a = group_result.country_results["A"].model_projection
    assert group_a.keys() == full_a.keys()
    assert group_result.portfolio_results.keys() == {"cases", "deaths", "cost"}
    for indicator, country_projection in full_a.items():
        pd.testing.assert_frame_equal(group_a[indicator], country_projection)

        # The fixture uses z=1.96, which matches the input model intervals.
        # With one modelled country, aggregation preserves that interval width
        # before any baseline scaling.
        years = group_result.portfolio_results[indicator].index
        country = country_projection.loc[2020:2030]
        assert list(years) == list(range(2020, 2031))
        central = country["model_central"]
        margin = (country["model_high"] - country["model_low"]) / 2
        expected = pd.DataFrame(
            {
                "model_central": central,
                "model_low": (central - margin).clip(lower=0),
                "model_high": central + margin,
            }
        )
        if indicator in {"cases", "deaths"}:
            baseline_a = full.database.partner_data.df.at[
                ("default", "A", 2020, indicator), "central"
            ]
            # A + C is three times A's partner baseline. B is excluded.
            expected *= (3 * baseline_a) / central.loc[2020]
            assert full_result.portfolio_results[indicator].at[
                2020, "model_central"
            ] == pytest.approx(6 * baseline_a)
        else:
            full_cost = central + full_result.country_results["B"].model_projection[
                "cost"
            ].loc[2020:2030, "model_central"]
            pd.testing.assert_series_equal(
                full_result.portfolio_results["cost"]["model_central"],
                full_cost,
                check_names=False,
                check_dtype=False,
            )

        pd.testing.assert_frame_equal(
            group_result.portfolio_results[indicator],
            expected,
            check_names=False,
            check_dtype=False,
        )


@pytest.mark.parametrize("approach", ["a", "b"])
def test_country_group_funding_output(grouped_analyses, approach):
    full, group = grouped_analyses
    method = f"portfolio_projection_approach_{approach}"
    full_result = getattr(full, method)()
    group_result = getattr(group, method)()
    assert full_result.tgf_funding_by_country == {"A": 2_000_000, "B": 3_000_000}
    assert full_result.non_tgf_funding_by_country == {"A": 19_000_000, "B": 18_900_000}
    assert group_result.tgf_funding_by_country == {"A": 2_000_000}
    assert group_result.non_tgf_funding_by_country == {"A": 19_000_000}


def test_country_group_keeps_full_portfolio_optimisation_inputs(grouped_analyses):
    full, group = grouped_analyses
    full_inputs = full.get_data_frames_for_approach_b()
    group_inputs = group.get_data_frames_for_approach_b()
    for name in ("tgf_budgets", "non_tgf_budgets", "model_results"):
        assert set(group_inputs[name]["country"]) == {"A", "B"}
        pd.testing.assert_frame_equal(group_inputs[name], full_inputs[name])


def test_unknown_country_group_fails(analysis_for_group):
    with pytest.raises(ValueError, match="Column 'UNKNOWN_GROUP' does not exist"):
        analysis_for_group("UNKNOWN_GROUP")
