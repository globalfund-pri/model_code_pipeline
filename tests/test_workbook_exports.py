import pandas as pd
import pytest
from openpyxl import load_workbook

from scripts.ic7.analyses import main_results_for_investment_case as ic7
from scripts.ic8.analyses import main_results_for_investment_case as ic8
from test_analysis import analysis, database
from tgftools.analysis import Analysis
from tgftools.filehandler import Parameters
from tgftools.report import Report


class DummyReport(Report):
    def __init__(self, hiv, tb, malaria, parameters):
        super().__init__(parameters=parameters)
        self.hiv = hiv

    def figures(self):
        projection = self.hiv.IC
        return {
            "Group": self.parameters.country_subset,
            "Countries": ",".join(projection.country_results),
            "Cost": projection.portfolio_results["cost"].at[2023, "model_central"],
            "Counterfactual cost": self.hiv.CF_InfAve.portfolio_results["cost"].at[2020, "model_central"],
            "Coverage": self.hiv.Info.get("Projection coverage"),
        }


def write_parameters(root, version, groups, run_analysis=True):
    path = root / f"src/scripts/{version}/shared/parameters.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"{Parameters.COUNTRY_SUBSETS_KEY} = {groups}\nRUN_ANALYSIS = {str(run_analysis).lower()}\n",
        encoding="utf-8",
    )


def read_figures(path):
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        return {key: value for _, key, value in workbook["stats"].values}
    finally:
        workbook.close()


@pytest.mark.parametrize(
    ("version", "entry_point", "basename", "counterfactual_cost"),
    [("ic7", ic7, "final_report", 100), ("ic8", ic8, "final_report_ic8", 300)],
)
def test_each_investment_case_exports_country_groups(
        analysis, tmp_path, monkeypatch, version, entry_point, basename, counterfactual_cost
):
    # Use the normal entry points and shared projection code on the dummy data.
    # Only the report template and data loaders are replaced for these fixtures.
    monkeypatch.setattr(entry_point, "get_root_path", lambda: tmp_path)
    monkeypatch.setattr(entry_point, "HTMReport", DummyReport)
    for disease in ("hiv", "tb", "malaria"):
        monkeypatch.setattr(entry_point, f"get_{disease}_analysis", lambda: analysis)
    (tmp_path / "sessions").mkdir()
    analysis.parameters.int_store["METHOD_FOR_ALLOCATION_IN_IC"] = "B"
    analysis.parameters.int_store["APPROACH_B_METHODS"] = ["ga_forwards"]
    analysis.parameters.int_store["NULL_START_YEAR"] = 2020
    analysis.region_info.region = pd.DataFrame(
        {"COE": [1, 0, 0], "SSA": [0, 0, 1]}, index=["A", "B", "C"]
    )

    # Give each scenario a known cost so reading the resulting workbook
    # verifies that the wrapper passed the correct scenario for its IC.
    model = analysis.database.model_results
    null = model.df.xs("cf_null", level="scenario_descriptor").copy()
    scenarios = {}
    for name, cost in {"CC_CC": 100, "NULL_NULL": 200, "CC_2022": 300, "NULL_2022": 400}.items():
        scenarios[name] = null.copy()
        scenarios[name].loc[pd.IndexSlice[:, :, :, "cost"], ["low", "central", "high"]] = cost
    model.df = pd.concat(
        [model.df, pd.concat(scenarios, names=["scenario_descriptor"])],
    ).sort_index()

    def get_partner(view):
        partner = view.database.partner_data.df.xs("default", level="scenario_descriptor")
        selected = partner.index.get_level_values("country").isin(view.country_subset)
        return partner.loc[selected, "central"].groupby(level=["year", "indicator"]).sum().unstack()

    monkeypatch.setattr(Analysis, "get_partner", get_partner)
    monkeypatch.setattr(Analysis, "get_gp", lambda view: view.gp.df["central"].unstack())
    original_projection = Analysis.portfolio_projection
    allocations = []

    def allocate(view):
        allocations.append(view.parameters.country_subset)
        return original_projection(view)

    monkeypatch.setattr(Analysis, "portfolio_projection", allocate)

    # A blank list writes the original basename and only the full portfolio.
    write_parameters(tmp_path, "ic8", "[]")
    write_parameters(tmp_path, version, "[]")
    baseline = tmp_path / f"{basename}.xlsx"
    entry_point.write_report_workbooks(baseline)
    baseline_figures = read_figures(baseline)
    assert baseline_figures["Countries"] == "A,B"
    assert set(tmp_path.glob("*.xlsx")) == {baseline}

    # COE contains one modelled country; SSA contains only an unmodelled one.
    write_parameters(tmp_path, version, '["COE", "SSA", "COE", "ALL"]')
    allocations.clear()
    entry_point.write_report_workbooks(baseline)
    coe = tmp_path / f"{basename}_subset_COE.xlsx"
    ssa = tmp_path / f"{basename}_subset_SSA.xlsx"
    assert set(tmp_path.glob("*.xlsx")) == {baseline, coe, ssa}
    assert read_figures(baseline) == baseline_figures
    assert allocations == ["ALL"] * 3

    figures = read_figures(coe)
    assert figures["Group"] == "COE"
    assert figures["Countries"] == "A"
    assert figures["Counterfactual cost"] == counterfactual_cost
    assert figures["Cost"] < baseline_figures["Cost"]
    missing = read_figures(ssa)
    assert missing["Group"] == "SSA"
    assert missing["Cost"] is None
    assert "No modelled countries" in missing["Coverage"]

    # Cached workbooks still match their groups and do not run an allocation.
    write_parameters(tmp_path, version, '["COE", "SSA"]', run_analysis=False)
    allocations.clear()
    entry_point.write_report_workbooks(baseline)
    assert allocations == []
    assert read_figures(coe) == figures
    assert read_figures(ssa) == missing


@pytest.mark.parametrize(("version", "entry_point"), [("ic7", ic7), ("ic8", ic8)])
def test_rejects_unknown_group_before_export(tmp_path, monkeypatch, version, entry_point):
    write_parameters(tmp_path, "ic8", "[]")
    write_parameters(tmp_path, version, '["COE", "unknown_group"]')
    monkeypatch.setattr(entry_point, "get_root_path", lambda: tmp_path)
    with pytest.raises(ValueError, match="unknown_group"):
        entry_point.write_report_workbooks(tmp_path / "report.xlsx")
    assert not list(tmp_path.glob("*.xlsx"))
