"""Do the analysis for all three diseases and produce the report"""

from pathlib import Path

from scripts.ic7.hiv.hiv_analysis import get_hiv_analysis
from scripts.ic7.malaria.malaria_analysis import get_malaria_analysis
from scripts.ic7.tb.tb_analysis import get_tb_analysis
from tgftools.analysis import Analysis
from tgftools.filehandler import Parameters
from tgftools.report import Report
from tgftools.report_workbooks import WorkbookReportRun, build_portfolio_projections
from scripts.ic7.shared.htm_report import HTMReport, SetOfPortfolioProjections
from tgftools.utils import get_root_path, open_file

""" This file holds information relating to running the analysis of the three disease model output and feed them into 
the report class. 

This class holds the following options: 
- to load the raw model data (see LOAD_DATA_FROM_RAW_FILES). These need to be loaded the first time the code is run, but
  can then be set to False to improve speed. NOTE: if any changes are made to the filehandler relating to the model 
  data, the data needs to be reloaded in order to be reflected. 
- to run the checks (see DO_CHECKS)
- to run the analysis (see RUN_ANALYSIS). These need to be run the first time the code is run, but can then be set to 
  False to improve speed. NOTE: if any changes are made to the analysis (e.g. running another scenario, funding 
  envelope, non-tgf scenario or counterfactual, the analysis needs to be re-run in order to be reflected.
- run approach A or B (comment out IC = analysis.portfolio_projection_approach_b to run approach a or 
  IC = analysis.portfolio_projection_approach_a() to run approach B. 
    

The final report containing the key stats and key graphs are saved under the name set at the bottom of this script.  
"""


def get_set_of_portfolio_projections(
        analysis: Analysis, full: SetOfPortfolioProjections | None = None
) -> SetOfPortfolioProjections:
    """Build IC7 projections with its scenario definitions."""
    return build_portfolio_projections(analysis, "CC_CC", "NULL_NULL", full=full)


def _report_run(root: Path, parameters: Parameters) -> WorkbookReportRun:
    analyses = {"hiv": get_hiv_analysis, "tb": get_tb_analysis, "malaria": get_malaria_analysis}
    return WorkbookReportRun(
        parameters=parameters,
        analyses=analyses,
        caches={disease: root / "sessions" / f"{disease}_projections.pkl" for disease in analyses},
        build_projections=get_set_of_portfolio_projections,
        report_factory=HTMReport,
        # Preserve the parameter sheet and report settings of the original IC7 workbook.
        main_report_parameters=Parameters(root / "src/scripts/ic8/shared/parameters.toml"),
    )


def get_report() -> Report:
    """Build the full-portfolio report."""
    root = get_root_path()
    return _report_run(root, Parameters(root / "src/scripts/ic7/shared/parameters.toml")).main_report()


def write_report_workbooks(filename: Path) -> None:
    """Write the main workbook and any groups selected in IC7's parameters."""
    root = get_root_path()
    _report_run(root, Parameters(root / "src/scripts/ic7/shared/parameters.toml")).write_workbooks(filename)


if __name__ == "__main__":
    # This is the entry report for running Reports for the HIV, TB and MALARIA combined.

    outputpath = get_root_path() / 'outputs'

    # Generate report
    filename = outputpath / 'final_report.xlsx'
    write_report_workbooks(filename)
    open_file(filename)
