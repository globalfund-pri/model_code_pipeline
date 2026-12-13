"""Shared portfolio report generation and workbook export for investment cases."""
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import NamedTuple, Optional

import pandas as pd

from tgftools.analysis import Analysis, PortfolioProjection
from tgftools.filehandler import Parameters, RegionInformation
from tgftools.report import Report
from tgftools.utils import load_var, save_var


class SetOfPortfolioProjections(NamedTuple):
    """Investment case projections and supporting data for one disease report."""

    IC: PortfolioProjection
    CF_InfAve: PortfolioProjection
    CF_LivesSaved: PortfolioProjection
    CF_LivesSaved_Malaria: pd.Series | pd.DataFrame
    CF_InfectionsAverted_Malaria: pd.Series | pd.DataFrame
    PARTNER: pd.DataFrame
    CF_forgraphs: pd.DataFrame
    Info: dict[str, str]


def build_portfolio_projections(
        analysis: Analysis, constant_coverage_scenario: str, lives_saved_scenario: str,
        full: Optional[SetOfPortfolioProjections] = None
) -> SetOfPortfolioProjections:
    """Build the report projections, reaggregating existing country results for a subgroup."""
    if full is None:
        ic = analysis.portfolio_projection()
        constant_coverage = analysis.portfolio_projection_counterfactual(constant_coverage_scenario)
        null = analysis.portfolio_projection_counterfactual(lives_saved_scenario)
    else:
        ic = analysis.regroup_projection(full.IC)
        constant_coverage = analysis.regroup_projection(full.CF_InfAve, counterfactual=constant_coverage_scenario)
        null = analysis.regroup_projection(full.CF_LivesSaved, counterfactual=lives_saved_scenario)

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


def _get_subset_projections(
        analysis: Analysis,
        full: SetOfPortfolioProjections,
        build_projections: Callable[..., SetOfPortfolioProjections],
) -> SetOfPortfolioProjections:
    """Keep the workbook structure when the group has no modelled countries for a disease."""
    group = analysis.parameters.country_subset
    if any(country in full.IC.country_results for country in analysis.country_subset):
        grouped = build_projections(analysis, full=full)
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


class WorkbookReportRun:
    """Generate the main report and optional country-group workbooks.

    Register the analysis loaders, projection builder and report class for the
    investment case. Configure exports with a list of case-sensitive membership
    columns from region_information.csv. An empty list writes just the main
    workbook. Rerun the analysis after changing the list or country membership.
    """

    def __init__(
            self,
            parameters: Parameters,
            analyses: Mapping[str, Callable[[], Analysis]],
            caches: Mapping[str, Path],
            build_projections: Callable[..., SetOfPortfolioProjections],
            report_factory: Callable[..., Report],
            main_report_parameters: Optional[Parameters] = None,
    ):
        self.parameters = parameters
        self.analyses = analyses
        self.caches = caches
        self.build_projections = build_projections
        self.report_factory = report_factory
        self.main_report_parameters = main_report_parameters or parameters

    def main_report(self) -> Report:
        """Build the full-portfolio report using its existing session filenames."""
        return next(self._reports(["ALL"]))[1]

    def write_workbooks(self, filename: Path) -> None:
        """Write the main workbook and one _subset_<flag> workbook per selected group."""
        configured = self.parameters.get(Parameters.COUNTRY_SUBSETS_KEY)
        if configured is None:
            configured = []
        if isinstance(configured, str):
            configured = [configured]  # Retain compatibility with single-group configurations.
        if not isinstance(configured, list) or any(not isinstance(group, str) for group in configured):
            raise ValueError(f"{Parameters.COUNTRY_SUBSETS_KEY} must be a list of country flag names.")

        groups = list(dict.fromkeys(["ALL", *configured]))
        if len(groups) > 1:
            region_info = RegionInformation()
            for group in groups[1:]:
                if "/" in group or "\\" in group:
                    raise ValueError(f"Country flag {group!r} cannot be used in a workbook filename.")
                region_info.get_countries_by_regional_flag(group)
                if not region_info.region[group].dropna().isin([0, 1]).all():
                    raise ValueError(f"Country flag {group!r} must use 0, 1 or blank in region_information.csv.")

        for group, report in self._reports(groups):
            report.report(self._subset_path(filename, group))

    def _reports(self, groups: list[str]) -> Iterator[tuple[str, Report]]:
        run_analysis = self.parameters.get("RUN_ANALYSIS")
        analyses = {}
        full_projections = {}
        for group in groups:
            projections = {}
            for disease, load_analysis in self.analyses.items():
                full_cache = self.caches[disease]
                cache = self._subset_path(full_cache, group)
                if run_analysis:
                    if group == "ALL":
                        analysis = load_analysis().for_country_subset("ALL")
                        projection = self.build_projections(analysis)
                        if len(groups) > 1:
                            analyses[disease] = analysis
                            full_projections[disease] = projection
                    else:
                        scoped = analyses[disease].for_country_subset(group)
                        projection = _get_subset_projections(scoped, full_projections[disease], self.build_projections)
                    save_var(projection, cache)
                else:
                    if not cache.is_file():
                        raise FileNotFoundError(f"Missing cached projections at {cache}. Run with RUN_ANALYSIS = true.")
                    if cache.stat().st_mtime_ns < full_cache.stat().st_mtime_ns:
                        raise ValueError(f"Cached projections at {cache} predate the full run. Set RUN_ANALYSIS = true.")
                    projection = load_var(cache)
                projections[disease] = projection

            parameters = self.main_report_parameters if group == "ALL" else self.parameters
            yield group, self.report_factory(**projections, parameters=parameters.for_country_subset(group))

    @staticmethod
    def _subset_path(path: Path, group: str) -> Path:
        return path if group == "ALL" else path.with_stem(f"{path.stem}_subset_{group}")
