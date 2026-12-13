"""Summarise changes in country disease-burden categories under the IC.

Burden is defined as projected deaths per capita.  The Low/Medium/High
thresholds are the disease-specific tertiles in the first year of the
Investment Case projection.  Those thresholds are held fixed in later years;
otherwise recalculating tertiles each year would (almost) force one third of
countries into every category and obscure genuine changes in burden.

Running this module writes an Excel workbook containing the definitions,
annual category membership, and year-to-year transitions::

    python -m scripts.ic8.analyses.country_transitions

Malaria uses population at risk (``par``) as its population denominator,
because that is the population measure supplied in the malaria model dump.
HIV and TB use ``population``.
"""

from __future__ import annotations

import argparse
from itertools import product
from pathlib import Path
from typing import Mapping, Sequence

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill

from tgftools.utils import get_root_path


# Set the cutoffs at the first and second tertiles of projected deaths per
# capita for each disease in the baseline year. Use the first projection year
# unless a baseline year is supplied, and apply the same cutoffs to every year.
# Low includes the first cutoff. Medium lies above the first cutoff and includes
# the second. High lies above the second cutoff.
BURDEN_CATEGORIES = ("Low", "Medium", "High")
BURDEN_QUANTILES = (1 / 3, 2 / 3)
DEFAULT_DENOMINATORS = {
    "hiv": "population",
    "tb": "population",
    "malaria": "par",
}
DEFAULT_SCENARIO = "IC"
RATE_MULTIPLIER = 100_000


def load_projection_dumps(
    input_directory: Path,
    denominators: Mapping[str, str] = DEFAULT_DENOMINATORS,
) -> dict[str, pd.DataFrame]:
    """Load one ``dump_ic_<disease>.csv`` file for each disease."""
    projections: dict[str, pd.DataFrame] = {}
    missing_files: list[Path] = []

    for disease in denominators:
        filename = input_directory / f"dump_ic_{disease}.csv"
        if not filename.exists():
            missing_files.append(filename)
            continue
        projections[disease] = pd.read_csv(filename)

    if missing_files:
        missing = "\n".join(f"  - {filename}" for filename in missing_files)
        raise FileNotFoundError(f"Missing projection dump file(s):\n{missing}")

    return projections


def calculate_country_burden(
    projection: pd.DataFrame,
    disease: str,
    denominator_indicator: str,
    scenario: str = DEFAULT_SCENARIO,
) -> pd.DataFrame:
    """Return annual projected deaths and deaths per capita by country.

    Only central estimates are used to assign burden categories.  The source
    data must contain exactly one deaths and denominator row for each
    country-year in the requested scenario.
    """
    required_columns = {
        "year",
        "country",
        "indicator",
        "scenario_descriptor",
        "model_central",
    }
    missing_columns = required_columns.difference(projection.columns)
    if missing_columns:
        raise ValueError(
            f"{disease}: missing required column(s): "
            f"{', '.join(sorted(missing_columns))}"
        )

    selected = projection.loc[
        (projection["scenario_descriptor"] == scenario)
        & projection["indicator"].isin(("deaths", denominator_indicator)),
        ["year", "country", "indicator", "model_central"],
    ].copy()

    available_indicators = set(selected["indicator"])
    required_indicators = {"deaths", denominator_indicator}
    if not required_indicators.issubset(available_indicators):
        missing = required_indicators.difference(available_indicators)
        raise ValueError(
            f"{disease}: scenario {scenario!r} has no data for indicator(s): "
            f"{', '.join(sorted(missing))}"
        )

    duplicates = selected.duplicated(
        subset=["year", "country", "indicator"], keep=False
    )
    if duplicates.any():
        examples = selected.loc[
            duplicates, ["year", "country", "indicator"]
        ].head().to_dict("records")
        raise ValueError(
            f"{disease}: duplicate country-year-indicator rows found: {examples}"
        )

    burden = (
        selected.pivot(
            index=["year", "country"],
            columns="indicator",
            values="model_central",
        )
        .rename_axis(columns=None)
        .reset_index()
        .rename(
            columns={
                "deaths": "deaths",
                denominator_indicator: "population_denominator",
            }
        )
    )
    incomplete = burden[["deaths", "population_denominator"]].isna().any(axis=1)
    if incomplete.any():
        examples = burden.loc[incomplete, ["year", "country"]].head()
        raise ValueError(
            f"{disease}: deaths and denominator do not align for all "
            f"country-years; examples: {examples.to_dict('records')}"
        )
    if (burden["population_denominator"] <= 0).any():
        examples = burden.loc[
            burden["population_denominator"] <= 0,
            ["year", "country", "population_denominator"],
        ].head()
        raise ValueError(
            f"{disease}: non-positive population denominator found; "
            f"examples: {examples.to_dict('records')}"
        )
    if (burden["deaths"] < 0).any():
        examples = burden.loc[
            burden["deaths"] < 0, ["year", "country", "deaths"]
        ].head()
        raise ValueError(
            f"{disease}: negative projected deaths found; "
            f"examples: {examples.to_dict('records')}"
        )

    burden.insert(0, "disease", disease)
    burden["year"] = burden["year"].astype(int)
    burden["deaths_per_capita"] = (
        burden["deaths"] / burden["population_denominator"]
    )
    burden["deaths_per_100k"] = (
        burden["deaths_per_capita"] * RATE_MULTIPLIER
    )
    return burden.sort_values(["year", "country"], ignore_index=True)


def assign_burden_categories(
    burden: pd.DataFrame,
    baseline_year: int | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Assign categories using fixed, disease-specific baseline tertiles."""
    required_columns = {"disease", "year", "country", "deaths_per_capita"}
    missing_columns = required_columns.difference(burden.columns)
    if missing_columns:
        raise ValueError(
            "Burden data missing required column(s): "
            f"{', '.join(sorted(missing_columns))}"
        )

    classified_frames: list[pd.DataFrame] = []
    definition_rows: list[dict[str, object]] = []
    low, medium, high = BURDEN_CATEGORIES

    for disease, disease_data in burden.groupby("disease", sort=True):
        first_year = int(disease_data["year"].min())
        definition_year = first_year if baseline_year is None else baseline_year
        baseline = disease_data.loc[disease_data["year"] == definition_year]
        if baseline.empty:
            raise ValueError(
                f"{disease}: baseline year {definition_year} is not available"
            )
        if baseline["deaths_per_capita"].isna().any():
            raise ValueError(f"{disease}: baseline burden contains missing values")

        low_max, medium_max = baseline["deaths_per_capita"].quantile(
            BURDEN_QUANTILES
        )
        if pd.isna(low_max) or pd.isna(medium_max):
            raise ValueError(f"{disease}: could not calculate baseline tertiles")

        classified = disease_data.copy()
        categories = pd.Series(high, index=classified.index)
        categories.loc[
            classified["deaths_per_capita"] <= medium_max
        ] = medium
        categories.loc[classified["deaths_per_capita"] <= low_max] = low
        classified["burden_category"] = pd.Categorical(
            categories, categories=BURDEN_CATEGORIES, ordered=True
        )
        classified_frames.append(classified)

        definition_rows.extend(
            [
                {
                    "disease": disease,
                    "baseline_year": definition_year,
                    "category": low,
                    "definition": f"deaths per 100,000 <= {low_max * RATE_MULTIPLIER:.6g}",
                    "lower_bound_deaths_per_100k": 0.0,
                    "upper_bound_deaths_per_100k": low_max * RATE_MULTIPLIER,
                    "baseline_country_count": int(
                        (baseline["deaths_per_capita"] <= low_max).sum()
                    ),
                },
                {
                    "disease": disease,
                    "baseline_year": definition_year,
                    "category": medium,
                    "definition": (
                        f"{low_max * RATE_MULTIPLIER:.6g} < deaths per 100,000 "
                        f"<= {medium_max * RATE_MULTIPLIER:.6g}"
                    ),
                    "lower_bound_deaths_per_100k": low_max * RATE_MULTIPLIER,
                    "upper_bound_deaths_per_100k": medium_max * RATE_MULTIPLIER,
                    "baseline_country_count": int(
                        (
                            (baseline["deaths_per_capita"] > low_max)
                            & (baseline["deaths_per_capita"] <= medium_max)
                        ).sum()
                    ),
                },
                {
                    "disease": disease,
                    "baseline_year": definition_year,
                    "category": high,
                    "definition": f"deaths per 100,000 > {medium_max * RATE_MULTIPLIER:.6g}",
                    "lower_bound_deaths_per_100k": medium_max * RATE_MULTIPLIER,
                    "upper_bound_deaths_per_100k": pd.NA,
                    "baseline_country_count": int(
                        (baseline["deaths_per_capita"] > medium_max).sum()
                    ),
                },
            ]
        )

    classified_burden = pd.concat(classified_frames, ignore_index=True)
    definitions = pd.DataFrame(definition_rows)
    definitions["category"] = pd.Categorical(
        definitions["category"], categories=BURDEN_CATEGORIES, ordered=True
    )
    definitions = definitions.sort_values(
        ["disease", "category"], ignore_index=True
    )
    return classified_burden, definitions


def make_membership_table(classified_burden: pd.DataFrame) -> pd.DataFrame:
    """List the count and ISO3 country codes in each category and year."""
    all_groups = pd.MultiIndex.from_tuples(
        [
            (disease, year, category)
            for disease, year in classified_burden[["disease", "year"]]
            .drop_duplicates()
            .sort_values(["disease", "year"])
            .itertuples(index=False, name=None)
            for category in BURDEN_CATEGORIES
        ],
        names=["disease", "year", "burden_category"],
    )
    membership = (
        classified_burden.groupby(
            ["disease", "year", "burden_category"], observed=True
        )["country"]
        .agg(
            country_count="nunique",
            countries=lambda values: ", ".join(sorted(values.unique())),
        )
        .reindex(all_groups, fill_value=0)
        .reset_index()
    )
    # reindex(fill_value=0) also fills a missing text cell with numeric zero.
    membership["countries"] = membership["countries"].replace(0, "")
    return membership


def make_count_table(membership: pd.DataFrame) -> pd.DataFrame:
    """Return a compact annual table with one count column per category."""
    counts = membership.pivot(
        index=["disease", "year"],
        columns="burden_category",
        values="country_count",
    ).reset_index()
    counts.columns.name = None
    counts = counts[["disease", "year", *BURDEN_CATEGORIES]]
    counts["Total"] = counts[list(BURDEN_CATEGORIES)].sum(axis=1)
    return counts


def make_transition_tables(
    classified_burden: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return summary and country-level tables for consecutive-year moves."""
    transition_frames: list[pd.DataFrame] = []

    for disease, disease_data in classified_burden.groupby("disease", sort=True):
        years = sorted(disease_data["year"].unique())
        categories_by_year = {
            year: disease_data.loc[
                disease_data["year"] == year, ["country", "burden_category"]
            ].rename(columns={"burden_category": "category"})
            for year in years
        }
        for from_year, to_year in zip(years, years[1:]):
            transitions = categories_by_year[from_year].merge(
                categories_by_year[to_year],
                on="country",
                how="outer",
                suffixes=("_from", "_to"),
                validate="one_to_one",
                indicator=True,
            )
            if not transitions["_merge"].eq("both").all():
                missing = transitions.loc[
                    transitions["_merge"] != "both", ["country", "_merge"]
                ].to_dict("records")
                raise ValueError(
                    f"{disease}: country coverage changes between {from_year} "
                    f"and {to_year}: {missing[:5]}"
                )
            transitions = transitions.drop(columns="_merge").rename(
                columns={
                    "category_from": "from_category",
                    "category_to": "to_category",
                }
            )
            transitions.insert(0, "to_year", int(to_year))
            transitions.insert(0, "from_year", int(from_year))
            transitions.insert(0, "disease", disease)
            transition_frames.append(transitions)

    detail = pd.concat(transition_frames, ignore_index=True)
    detail["transition"] = (
        detail["from_category"].astype(str)
        + " -> "
        + detail["to_category"].astype(str)
    )
    detail = detail.sort_values(
        ["disease", "from_year", "from_category", "to_category", "country"],
        ignore_index=True,
    )

    summary = (
        detail.groupby(
            ["disease", "from_year", "to_year", "from_category", "to_category"],
            observed=True,
        )["country"]
        .agg(
            country_count="nunique",
            countries=lambda values: ", ".join(sorted(values.unique())),
        )
    )
    complete_index = pd.MultiIndex.from_tuples(
        [
            (disease, from_year, to_year, from_category, to_category)
            for (disease, from_year, to_year), from_category, to_category in product(
                detail[["disease", "from_year", "to_year"]]
                .drop_duplicates()
                .itertuples(index=False, name=None),
                BURDEN_CATEGORIES,
                BURDEN_CATEGORIES,
            )
        ],
        names=[
            "disease",
            "from_year",
            "to_year",
            "from_category",
            "to_category",
        ],
    )
    summary = summary.reindex(complete_index, fill_value=0).reset_index()
    summary["countries"] = summary["countries"].replace(0, "")
    return summary, detail


def build_transition_tables(
    projections: Mapping[str, pd.DataFrame],
    denominators: Mapping[str, str] = DEFAULT_DENOMINATORS,
    scenario: str = DEFAULT_SCENARIO,
    baseline_year: int | None = None,
) -> dict[str, pd.DataFrame]:
    """Build all burden-category output tables from disease projections."""
    missing_diseases = set(denominators).difference(projections)
    if missing_diseases:
        raise ValueError(
            "No projection supplied for disease(s): "
            f"{', '.join(sorted(missing_diseases))}"
        )

    burden = pd.concat(
        [
            calculate_country_burden(
                projection=projections[disease],
                disease=disease,
                denominator_indicator=denominator,
                scenario=scenario,
            )
            for disease, denominator in denominators.items()
        ],
        ignore_index=True,
    )
    classified, definitions = assign_burden_categories(
        burden, baseline_year=baseline_year
    )
    definitions.insert(2, "scenario_descriptor", scenario)
    definitions.insert(
        3,
        "population_denominator_indicator",
        definitions["disease"].map(denominators),
    )
    membership = make_membership_table(classified)
    transition_summary, transition_detail = make_transition_tables(classified)

    return {
        "category_counts": make_count_table(membership),
        "category_membership": membership,
        "definitions": definitions,
        "transition_summary": transition_summary,
        "transition_detail": transition_detail,
        "country_burden": classified,
    }


def write_transition_workbook(
    tables: Mapping[str, pd.DataFrame], filename: Path
) -> None:
    """Write transition tables to a formatted Excel workbook."""
    filename.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(filename, engine="openpyxl") as writer:
        for sheet_number, (sheet_name, table) in enumerate(tables.items()):
            export_table = table.copy()
            for column in export_table.select_dtypes(include="category").columns:
                export_table[column] = export_table[column].astype(str)
            export_table.to_excel(writer, sheet_name=sheet_name, index=False)

            worksheet = writer.sheets[sheet_name]
            worksheet.freeze_panes = "A2"
            worksheet.auto_filter.ref = worksheet.dimensions
            worksheet.sheet_view.showGridLines = False
            worksheet.sheet_properties.tabColor = (
                "1F4E78" if sheet_number < 2 else "9EADBA"
            )

            header_fill = PatternFill("solid", fgColor="1F4E78")
            header_font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
            body_font = Font(name="Arial", size=10, color="222222")
            for cell in worksheet[1]:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(
                    horizontal="center", vertical="center", wrap_text=True
                )

            for row in worksheet.iter_rows(min_row=2):
                for cell in row:
                    cell.font = body_font
                    cell.alignment = Alignment(vertical="center")

            for column_number, column_name in enumerate(export_table.columns, 1):
                cells = worksheet.iter_cols(
                    min_col=column_number,
                    max_col=column_number,
                    min_row=2,
                )
                column_cells = next(cells)
                if column_name in {
                    "deaths",
                    "population_denominator",
                    "country_count",
                    "baseline_country_count",
                    "year",
                    "baseline_year",
                    "from_year",
                    "to_year",
                    "Total",
                    *BURDEN_CATEGORIES,
                }:
                    for cell in column_cells:
                        cell.number_format = "#,##0"
                        cell.alignment = Alignment(
                            horizontal="right", vertical="center"
                        )
                elif column_name == "deaths_per_capita":
                    for cell in column_cells:
                        cell.number_format = "0.00000000"
                        cell.alignment = Alignment(
                            horizontal="right", vertical="center"
                        )
                elif "deaths_per_100k" in column_name:
                    for cell in column_cells:
                        cell.number_format = "0.00"
                        cell.alignment = Alignment(
                            horizontal="right", vertical="center"
                        )

            worksheet.row_dimensions[1].height = 30
            for column_cells in worksheet.columns:
                values = [
                    "" if cell.value is None else str(cell.value)
                    for cell in column_cells
                ]
                width = min(max(map(len, values)) + 2, 60)
                worksheet.column_dimensions[column_cells[0].column_letter].width = width


def generate_country_transition_workbook(
    input_directory: Path,
    output_file: Path,
    scenario: str = DEFAULT_SCENARIO,
    baseline_year: int | None = None,
) -> dict[str, pd.DataFrame]:
    """Load projection dumps, make tables, write them, and return them."""
    projections = load_projection_dumps(input_directory)
    tables = build_transition_tables(
        projections,
        scenario=scenario,
        baseline_year=baseline_year,
    )
    write_transition_workbook(tables, output_file)
    return tables


def parse_args(args: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    root = get_root_path()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input-directory",
        type=Path,
        default=root / "outputs" / "dump_files",
        help="Directory containing dump_ic_hiv.csv, dump_ic_tb.csv, and dump_ic_malaria.csv",
    )
    parser.add_argument(
        "--output-file",
        type=Path,
        default=root / "outputs" / "country_burden_transitions.xlsx",
        help="Excel workbook to create",
    )
    parser.add_argument(
        "--scenario",
        default=DEFAULT_SCENARIO,
        help="Scenario descriptor to analyse (default: IC)",
    )
    parser.add_argument(
        "--baseline-year",
        type=int,
        default=None,
        help="Year used to define tertiles (default: first available year)",
    )
    return parser.parse_args(args)


def main(args: Sequence[str] | None = None) -> Path:
    """Command-line entry point. Return the generated workbook path."""
    options = parse_args(args)
    generate_country_transition_workbook(
        input_directory=options.input_directory,
        output_file=options.output_file,
        scenario=options.scenario,
        baseline_year=options.baseline_year,
    )
    print(f"Wrote country burden transition tables to {options.output_file}")
    return options.output_file


if __name__ == "__main__":
    main()
