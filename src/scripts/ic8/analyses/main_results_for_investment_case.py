"""
This script is the one to run if you want to run the full analysis for all three diseases and produce the final
report containing the graphs and key stats. Please read the below carefully before running this script.
"""
from pathlib import Path
from typing import Iterator, Optional

import pandas as pd

from scripts.ic8.hiv.hiv_analysis import get_hiv_analysis
from scripts.ic8.malaria.malaria_analysis import get_malaria_analysis
from scripts.ic8.tb.tb_analysis import get_tb_analysis
from tgftools.analysis import Analysis, PortfolioProjection
from tgftools.filehandler import Parameters, RegionInformation
from tgftools.report import Report
from scripts.ic8.shared.htm_report import HTMReport, SetOfPortfolioProjections
from tgftools.utils import get_root_path, save_var, load_var, open_file

""" This file can be used to run the analyses of the three disease model output and feed them into the report. 

This script has the following information and generated the following: 
- It maps the main scenario and counterfactuals that will be used in the htm_report script. NOTE: be sure to review 
  these and update them as necessary. For example in IC7 the counterfactual name was different than this IC
- It 'dumps' the data needed for other pieces for work, i.e. Nick's work on freed-up capacity and Stephen's work on ROI, 
  and inequality. This part of the script sets the scenarios that need to be 'dumped' and will output all the indicators
  NOTE: be sure to review this and set the correct scenarios that need to be saved, i.e. in IC7 the main scenario was 
  called 'IC_IC', now called 'IC' and make sure all the indicators needed are included in both the disease-specific
  filehandler and defined in the parameter.toml.
- It generated the final report containing the graphs and key stats, saved under the name at the bottom of the script. 

This class holds the following options: 
- To load the raw model data (see LOAD_DATA_FROM_RAW_FILES). This option load the raw model data, cleans it in the 
  disease specific filehandler and put the data in a specific dataframe and performs basic checks. If you running this 
  script for the first time, this option needs to be set to "True" for the code to run. After that it can be set to 
  "False" to increase speed. NOTE: if any changes are made to i) the filehandlers (core filehandler or 
   disease specific filehandler) or ii) to the model data or list of countries, the data needs to be reloaded in order 
   to be reflected. 
- To run the checks (see DO_CHECKS). NOTE: Given the format of the model data, the funding fractions had to be coded up
  differently for the checks compared to the analysis. As such it is recommended that checks are run from the disease 
  specific checks, e.g. hiv_checks.py. More information on how to run the checks can be found there. To perform the 
  analysis and and to account for the above point on funding fractions go to each disease-specific filehandler
  and ensure that in the class e.g. ModelResultsHiv(HIVMixin, ModelResults) the checks are set to 0. There should be two 
  instances in hiv, one in tb and none in malaria. You can search for "check = ".  
- To run the analysis (see RUN_ANALYSIS). This option runs the analysis itself, i.e. Approach A or B. This option needs
  to be set to "True" for the code to run. After that, this option can be set to "False" to increase running speed. 
  NOTE: if any changes are made to the analysis (e.g. running another scenario, another funding 
  envelope, another non-tgf scenario or new funding data), the analysis needs to be re-run in order to reflect these 
  updates.
- NOTE: if load_data_from_raw_files and run_analysis under dump_projections are set to false it may not update the data 
  being saved for Nick and Stephen and may result in errors. 
  
All parameters and files defining this analysis are set out in the following two files: 
- The parameters.toml file, which outlines all the key parameters outlining the analysis, list of scenarios and how they 
  are mapped compared to cc, null and gp, the list of modelled and portfolio countries to run as well as the list of the 
  variables and how these should be handled (scaled to portfolio or not).
- The filepaths.toml, which outlines which model data and funding data to be used for this analysis.  

The final report containing the key stats and key graphs are saved under the name set at the bottom of this script.  
"""


def get_set_of_portfolio_projections(
        analysis: Analysis, full: Optional[SetOfPortfolioProjections] = None
) -> SetOfPortfolioProjections:
    """Build the report projections, reaggregating existing country results for a subgroup."""
    if full is None:
        ic = analysis.portfolio_projection()
        constant_coverage = analysis.portfolio_projection_counterfactual("CC_2022")
        null = analysis.portfolio_projection_counterfactual("NULL_2022")
    else:
        ic = analysis.regroup_projection(full.IC)
        constant_coverage = analysis.regroup_projection(full.CF_InfAve, counterfactual="CC_2022")
        null = analysis.regroup_projection(full.CF_LivesSaved, counterfactual="NULL_2022")

    return SetOfPortfolioProjections(
        IC=ic,
        CF_InfAve=constant_coverage,
        CF_LivesSaved=null,
        CF_LivesSaved_Malaria=analysis.get_counterfactual_lives_saved_malaria(),
        CF_InfectionsAverted_Malaria=analysis.get_counterfactual_infections_averted_malaria(),
        PARTNER=analysis.get_partner(),
        CF_forgraphs=analysis.get_gp(),
        Info={
            "Years of funding: ": str(analysis.years_for_funding),
            "Main scenario name: ": analysis.scenario_descriptor,
            "Adjustment for innovation was applied:": analysis.innovation_on,
            "Did we handle out of bounds costs: ": analysis.handle_out_of_bounds_costs,
            "Files used for PF data: ": str(analysis.database.pf_input_data.path),
            "Files used for partner data: ": str(analysis.database.partner_data.path),
            "Files used for model output: ": str(analysis.database.model_results.path),
            "Assumptions for non-GF funding: ": str(analysis.non_tgf_funding.path),
            "Assumptions for TGF funding: ": str(analysis.tgf_funding.path),
        }
    )


def get_report() -> Report:
    """Build the all-country report for callers that only need the main workbook."""
    project_root = get_root_path()
    parameters = Parameters(project_root / "src" / "scripts" / "ic8" / "shared" / "parameters.toml")
    return next(_get_reports(project_root, parameters, ["ALL"]))[1]


def _get_subset_projections(analysis: Analysis, full: SetOfPortfolioProjections) -> SetOfPortfolioProjections:
    """Keep the workbook structure when the group has no modelled countries for a disease."""
    group = analysis.parameters.country_subset
    if any(country in full.IC.country_results for country in analysis.country_subset):
        grouped = get_set_of_portfolio_projections(analysis, full=full)
        return grouped._replace(
            PARTNER=grouped.PARTNER.reindex_like(full.PARTNER),
            Info={**grouped.Info, "Country subset": group},
        )

    missing = float("nan")

    def blank_projection(projection: PortfolioProjection) -> PortfolioProjection:
        return PortfolioProjection({}, {}, {}, {
            indicator: series * missing for indicator, series in projection.portfolio_results.items()
        })

    return SetOfPortfolioProjections(
        IC=blank_projection(full.IC),
        CF_InfAve=blank_projection(full.CF_InfAve),
        CF_LivesSaved=blank_projection(full.CF_LivesSaved),
        CF_LivesSaved_Malaria=full.CF_LivesSaved_Malaria * missing,
        CF_InfectionsAverted_Malaria=full.CF_InfectionsAverted_Malaria * missing,
        PARTNER=analysis.get_partner().reindex_like(full.PARTNER),
        CF_forgraphs=full.CF_forgraphs * missing,
        Info={
            **full.Info,
            "Country subset": group,
            "Projection coverage": "No modelled countries for this disease in the group",
        },
    )


def _get_reports(
        project_root: Path, parameters: Parameters, groups: list[str]
) -> Iterator[tuple[str, HTMReport]]:
    """Build the ALL report first and reuse its country projections in the group reports."""
    run_analysis = parameters.get("RUN_ANALYSIS")
    diseases = ("hiv", "tb", "malaria")
    if run_analysis:
        analyses = {
            "hiv": get_hiv_analysis().for_country_subset("ALL"),
            "tb": get_tb_analysis().for_country_subset("ALL"),
            "malaria": get_malaria_analysis().for_country_subset("ALL"),
        }
        full_projections = {
            disease: get_set_of_portfolio_projections(analysis)
            for disease, analysis in analyses.items()
        }

    for group in groups:
        suffix = "" if group == "ALL" else f"_subset_{group}"
        projections = {}
        for disease in diseases:
            full_cache = project_root / "sessions" / f"{disease}_analysis_ic8.pkl"
            cache = full_cache.with_stem(f"{full_cache.stem}{suffix}")
            if run_analysis:
                full = full_projections[disease]
                if group == "ALL":
                    projections[disease] = full
                else:
                    scoped = analyses[disease].for_country_subset(group)
                    projections[disease] = _get_subset_projections(scoped, full)
                save_var(projections[disease], cache)
            else:
                if not cache.is_file():
                    raise FileNotFoundError(f"Missing cached projections at {cache}. Run with RUN_ANALYSIS = true.")
                if cache.stat().st_mtime_ns < full_cache.stat().st_mtime_ns:
                    raise ValueError(f"Cached projections at {cache} predate the full run. Set RUN_ANALYSIS = true.")
                projections[disease] = load_var(cache)

        yield group, HTMReport(**projections, parameters=parameters.for_country_subset(group))


def write_report_workbooks(filename: Path) -> None:
    """Export the full report and one workbook per configured country flag.

    Use a TOML list of case-sensitive flag names from region_information.csv.
    Add or remove names to control the _subset_<flag> exports. Use [] for only
    the full report. Set RUN_ANALYSIS = true after changing the list or membership
    flags to rebuild the cached projections.
    """
    project_root = get_root_path()
    parameters = Parameters(project_root / "src" / "scripts" / "ic8" / "shared" / "parameters.toml")
    configured = parameters.get(Parameters.COUNTRY_SUBSETS_KEY)
    if isinstance(configured, str):
        configured = [configured]  # Accept an existing single-group configuration.
    if not isinstance(configured, list) or any(not isinstance(group, str) for group in configured):
        raise ValueError(f"{Parameters.COUNTRY_SUBSETS_KEY} must be a list of country flag names.")

    groups = list(dict.fromkeys(["ALL", *configured]))
    region_info = RegionInformation()
    for group in groups[1:]:
        if "/" in group or "\\" in group:
            raise ValueError(f"Country flag {group!r} cannot be used in a workbook filename.")
        region_info.get_countries_by_regional_flag(group)
        if not region_info.region[group].dropna().isin([0, 1]).all():
            raise ValueError(f"Country flag {group!r} must use 0, 1 or blank in region_information.csv.")

    for group, report in _get_reports(project_root, parameters, groups):
        destination = filename if group == "ALL" else filename.with_stem(f"{filename.stem}_subset_{group}")
        report.report(destination)


def dump_projection_to_file(proj, filename):
    """Write the contents of this projection to a csv file."""
    list_of_dfs = list()  # list of mini dataframes for each indicator for each country

    # Make a list of scenarios that should be saved
    for scenario_descriptor, country_results in zip(
        ['IC', 'CC_2022', 'NULL_2022', ],
        [proj.IC.country_results, proj.CF_InfAve.country_results, proj.CF_LivesSaved.country_results, ]
    ):
        for country in country_results.keys():
            y = country_results[country].model_projection
            indicators = y.keys()
            years = range(2022, 2031)
            for indicator in indicators:
                df = y[indicator][['model_central', 'model_high', 'model_low']].loc[years].reset_index()
                df['indicator'] = indicator
                df['country'] = country
                df['scenario_descriptor'] = scenario_descriptor
                list_of_dfs.append(df)

        # Build a whole df for export
        whole_df = pd.concat(list_of_dfs, axis=0)

        # save the df to csv
        whole_df.to_csv(filename, index=False)


def dump_ic_scenario_to_file(filename_stub: Optional[Path] = None) -> None:
    project_root = get_root_path()

    parameters = Parameters(project_root / "src" / "scripts" / "ic8" / "shared" / "parameters.toml")
    run_analysis = parameters.get('RUN_ANALYSIS')

    if filename_stub is None:
        print('We need a filename!!')
        return

    if run_analysis:
        # Run the analyses
        hiv_projections = get_set_of_portfolio_projections(get_hiv_analysis())
        save_var(hiv_projections, project_root / "sessions" / "hiv_analysis_ic8.pkl")

        tb_projections = get_set_of_portfolio_projections(get_tb_analysis())
        save_var(tb_projections, project_root / "sessions" / "tb_analysis_ic8.pkl")

        malaria_projections = get_set_of_portfolio_projections(get_malaria_analysis())
        save_var(malaria_projections, project_root / "sessions" / "malaria_analysis_ic8.pkl")

    else:
        # Load the projections
        hiv_projections = load_var(project_root / "sessions" / "hiv_analysis_ic8.pkl")
        tb_projections = load_var(project_root / "sessions" / "tb_analysis_ic8.pkl")
        malaria_projections = load_var(project_root / "sessions" / "malaria_analysis_ic8.pkl")

    # Dump to file
    for (disease, proj) in zip(
            ('hiv', 'tb', 'malaria'),
            (hiv_projections, tb_projections, malaria_projections)
    ):
        dump_projection_to_file(proj=proj, filename=f"{filename_stub}_{disease}.csv")


if __name__ == "__main__":

    outputpath = get_root_path() / 'outputs'

    # Generate report
    filename = outputpath / 'final_report_ic8.xlsx'
    write_report_workbooks(filename)
    open_file(filename)

    # This will dump the data to csv for Nick and Stephen
    # dump_ic_scenario_to_file(filename_stub=Path(str(outputpath) + "/dump_ic"))
