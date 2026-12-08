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
from tgftools.filehandler import Gp, NonTgfFunding, Parameters, TgfFunding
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


@pytest.fixture
def analysis(database):
    return Analysis(
        database=database,
        tgf_funding=TgfFunding(path_to_data_for_tests / "tgf_funding.csv"),
        non_tgf_funding=NonTgfFunding(path_to_data_for_tests / "non_tgf_funding.csv"),
        parameters=Parameters(path_to_data_for_tests / "parameters.toml")
    )


def test_analysis_approach_a(analysis):
    rtn = analysis.portfolio_projection_approach_a()
    assert isinstance(rtn, PortfolioProjection)


def test_analysis_approach_b(analysis):
    rtn = analysis.portfolio_projection_approach_b()
    assert isinstance(rtn, PortfolioProjection)


def test_ic8_group_reuses_full_optimised_country_projection(analysis, monkeypatch):
    analysis.parameters.int_store["APPROACH_B_METHODS"] = ["ga_forwards"]
    full = analysis.portfolio_projection_approach_b()
    analysis.region_info.region = pd.DataFrame(
        {"ONE_COUNTRY": [1, 0]}, index=["A", "B"]
    )

    def unexpected_optimisation():
        pytest.fail("A reporting view must use the full run's allocation.")

    monkeypatch.setattr(analysis, "_approach_b", unexpected_optimisation)
    group = analysis.for_country_subset("ONE_COUNTRY")
    projection = group.regroup_projection(full)

    assert set(analysis.country_subset) == {"A", "B", "C"}
    assert set(projection.country_results) == {"A"}
    assert projection.country_results["A"] is full.country_results["A"]
    assert projection.tgf_funding_by_country == {"A": full.tgf_funding_by_country["A"]}
    pd.testing.assert_series_equal(
        projection.portfolio_results["cost"]["model_central"],
        full.country_results["A"].model_projection["cost"].loc[2020:2030, "model_central"],
        check_names=False,
    )


def test_country_group_with_zero_model_baseline_has_no_scaled_estimate(analysis):
    analysis.region_info.region = pd.DataFrame({"ONE_COUNTRY": [1]}, index=["A"])
    group = analysis.for_country_subset("ONE_COUNTRY")
    cases = pd.DataFrame({"model_central": [0.0, 5.0]}, index=[2020, 2021])

    result = group._scale_up_for_non_modelled_countries({"cases": cases}, "none")

    assert result["cases"]["model_central"].isna().all()


def test_country_group_rebuilds_gp_from_the_analysis_inputs(analysis):
    class ModelBasedGp(Gp):
        def _build_df(self, fixed_gp, model_results, partner_data, parameters):
            countries = parameters.get_modelled_countries_for("diseaseX")
            return model_results.df.loc[
                ("alternative", 0.8, countries, slice(None), ["cases"]), ["central"]
            ].groupby(level=["year", "indicator"]).sum()

    model = analysis.database.model_results
    analysis.gp = analysis.database.gp = ModelBasedGp(
        fixed_gp=None,
        model_results=model,
        partner_data=analysis.database.partner_data,
        parameters=analysis.parameters,
    )
    analysis.region_info.region = pd.DataFrame({"ONE_COUNTRY": [1, 0]}, index=["A", "B"])
    full_gp = analysis.get_gp()
    expected = model.df.at[("alternative", 0.8, "A", 2020, "cases"), "central"]

    # Frontier filtering replaces the model frame. The GP still uses the
    # original inputs, including country A's funding fraction of 0.8.
    model.df = model.df.drop(index="A", level="country")
    group = analysis.for_country_subset("ONE_COUNTRY")
    assert group.get_gp().at[2020, "cases"] == expected
    assert full_gp.at[2020, "cases"] > expected
    assert analysis.get_gp().equals(full_gp)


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
