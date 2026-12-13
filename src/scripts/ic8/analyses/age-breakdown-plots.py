"""Produce graphs of age breakdowns for IC8 analyses."""


from pathlib import Path
from textwrap import fill

import matplotlib.pyplot as plt
import pandas as pd
import seaborn as sns
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.ticker import EngFormatter

from tgftools.utils import get_root_path

# Get the output directory
outputpath = get_root_path() / 'outputs'

# Load the input files for each disease
files = {
    disease: outputpath / 'dump_files' / f'dump_ic_{disease}.csv'
    for disease in ('hiv', 'tb', 'malaria')
}

# Read the data into a dictionary
data = {
    k: pd.read_csv(v)
    for k, v in files.items()
}


# Age groups are encoded as suffixes on some indicator names in the dump files.
# Keep this mapping explicit: using a general numeric pattern would, for example,
# mistake the CD4 bands in the HIV ``notx...`` indicators for age groups.
AGE_GROUPS = {
    '0to4': '0-4',
    '5to9': '5-9',
    '5to14': '5-14',
    '10to14': '10-14',
    '15to19': '15-19',
    '15plus': '15+',
    '20to24': '20-24',
    '25to29': '25-29',
    '30to34': '30-34',
    '35to39': '35-39',
    '40to44': '40-44',
    '45to49': '45-49',
    '50to54': '50-54',
    '55to59': '55-59',
    '60to64': '60-64',
    '65to69': '65-69',
    '70to74': '70-74',
    '75to79': '75-79',
    '80': '80+',
}

# HIV indicators describing people not on treatment put the age group directly
# after ``notx`` and then append a CD4 band, rather than using an age suffix.
HIV_NOTX_AGE_GROUPS = {
    'less5': '0-4',
    '5to14': '5-14',
    '15plus': '15+',
}


def separate_age_dimension(df: pd.DataFrame) -> pd.DataFrame:
    """Return all rows with indicator and age group separated.

    Rows without an age-specific indicator are labelled ``All Ages``.
    ``age_group`` is ordered categorically so that it remains a normal column
    in the long-format data and sorts chronologically for plotting/grouping.
    """
    suffix_pattern = '|'.join(
        sorted(AGE_GROUPS, key=len, reverse=True)
    )
    indicator_parts = df['indicator'].str.extract(
        rf'^(?P<indicator>.+?)(?P<age_code>{suffix_pattern})$'
    )
    has_age_dimension = indicator_parts['age_code'].notna()

    separated_indicators = df['indicator'].copy()
    separated_indicators.loc[has_age_dimension] = indicator_parts.loc[
        has_age_dimension, 'indicator'
    ]
    age_groups = pd.Series('All Ages', index=df.index)
    age_groups.loc[has_age_dimension] = indicator_parts.loc[
        has_age_dimension, 'age_code'
    ].map(AGE_GROUPS)

    # The HIV ``notx`` family has both age and CD4 dimensions embedded in each
    # indicator. Remove only the age component, retaining its CD4 component in
    # the indicator name (for example, notx5to14cd200to349 becomes
    # notxcd200to349 with age_group 5-14).
    notx_parts = df['indicator'].str.extract(
        r'^(?P<prefix>notx)'
        r'(?P<age_code>less5|5to14|15plus)'
        r'(?P<detail>.+)$'
    )
    has_embedded_age = notx_parts['age_code'].notna()
    separated_indicators.loc[has_embedded_age] = (
        notx_parts.loc[has_embedded_age, 'prefix']
        + notx_parts.loc[has_embedded_age, 'detail']
    )
    age_groups.loc[has_embedded_age] = notx_parts.loc[
        has_embedded_age, 'age_code'
    ].map(HIV_NOTX_AGE_GROUPS)

    separated_data = df.copy()
    separated_data['indicator'] = separated_indicators
    separated_data.insert(
        separated_data.columns.get_loc('indicator') + 1,
        'age_group',
        pd.Categorical(
            age_groups,
            categories=['All Ages', *AGE_GROUPS.values()],
            ordered=True,
        ),
    )

    return separated_data


# Retain one complete long-format data frame per disease, with a consistent age
# dimension added to both age-specific and all-ages indicators.
age_data = {
    disease: separate_age_dimension(df)
    for disease, df in data.items()
}


SCENARIOS = {
    'IC': 'Investment Case',
    'CC_2022': 'Constant Coverage',
}


def prepare_plot_data(disease_data: pd.DataFrame) -> pd.DataFrame:
    """Aggregate age-specific central estimates across all countries."""
    plot_data = disease_data.loc[
        (disease_data['age_group'] != 'All Ages')
        & disease_data['scenario_descriptor'].isin(SCENARIOS)
    ].copy()

    # The notx rows partition each age group into mutually exclusive CD4 bands.
    # Sum those strata to make one comparable notx age series.
    plot_data['indicator'] = plot_data['indicator'].mask(
        plot_data['indicator'].str.startswith('notx'),
        'notx',
    )

    return (
        plot_data.groupby(
            ['indicator', 'scenario_descriptor', 'year', 'age_group'],
            observed=True,
            as_index=False,
        )['model_central']
        .sum()
    )


def write_age_breakdown_plots(
        disease_data: dict[str, pd.DataFrame],
        filename: Path,
        years_to_plot: tuple[int, ...] = (2022, 2026, 2030),
        preview_directory: Path | None = None,
) -> None:
    """Write one age-profile page per disease and indicator to a PDF."""
    filename.parent.mkdir(parents=True, exist_ok=True)
    if preview_directory is not None:
        preview_directory.mkdir(parents=True, exist_ok=True)
    sns.set_theme(style='whitegrid', context='notebook')
    scenario_colours = {
        'IC': '#0072B2',
        'CC_2022': '#D55E00',
    }
    page_number = 0

    with PdfPages(filename) as pdf:
        for disease, frame in disease_data.items():
            plot_data = prepare_plot_data(frame)
            indicators = sorted(plot_data['indicator'].unique())

            for indicator in indicators:
                indicator_data = plot_data.loc[
                    plot_data['indicator'] == indicator
                ]
                age_groups = (
                    indicator_data['age_group']
                    .drop_duplicates()
                    .sort_values()
                    .astype(str)
                    .tolist()
                )
                # A valid age profile needs at least two age groups.
                if len(age_groups) < 2:
                    continue

                available_years = set(indicator_data['year'].astype(int))
                displayed_years = [
                    year for year in years_to_plot
                    if year in available_years
                ]
                if not displayed_years:
                    continue

                page_number += 1
                fig, axes = plt.subplots(
                    1,
                    len(displayed_years),
                    figsize=(15, 6.5),
                    sharey=True,
                )
                fig.subplots_adjust(
                    left=0.065,
                    right=0.99,
                    bottom=0.17,
                    top=0.82,
                    wspace=0.03,
                )
                if len(displayed_years) == 1:
                    axes = [axes]

                legend_handles = []
                legend_labels = []
                for axis, year in zip(axes, displayed_years):
                    year_data = indicator_data.loc[
                        indicator_data['year'].astype(int) == year
                    ]
                    for scenario, scenario_label in SCENARIOS.items():
                        values = (
                            year_data.loc[
                                year_data['scenario_descriptor'] == scenario
                            ]
                            .set_index('age_group')['model_central']
                            .reindex(age_groups)
                        )
                        line, = axis.plot(
                            age_groups,
                            values,
                            color=scenario_colours[scenario],
                            marker='o',
                            linewidth=2,
                            markersize=4,
                            label=scenario_label,
                        )
                        if year == displayed_years[0]:
                            legend_handles.append(line)
                            legend_labels.append(scenario_label)

                    axis.set_title(str(year), fontweight='bold')
                    axis.set_xlabel('Age group (years)')
                    axis.tick_params(axis='x', rotation=55, labelsize=8)
                    axis.margins(x=0.04)
                    axis.yaxis.set_major_formatter(EngFormatter(sep=''))

                axes[0].set_ylabel('Central estimate, all countries')
                fig.suptitle(
                    fill(
                        f'{disease.upper()}: {indicator} by age group',
                        width=80,
                    ),
                    fontsize=17,
                    fontweight='bold',
                    y=0.97,
                )
                fig.legend(
                    legend_handles,
                    legend_labels,
                    loc='upper center',
                    bbox_to_anchor=(0.5, 0.91),
                    ncol=len(SCENARIOS),
                    frameon=False,
                )
                fig.text(
                    0.01,
                    0.01,
                    'Values are summed across all countries in the disease dataset.',
                    fontsize=8,
                    color='#555555',
                )
                fig.text(
                    0.99,
                    0.01,
                    f'Page {page_number}',
                    ha='right',
                    fontsize=8,
                    color='#555555',
                )
                pdf.savefig(fig, dpi=200)
                if preview_directory is not None:
                    fig.savefig(
                        preview_directory
                        / f'{page_number:02d}_{disease}_{indicator}.png',
                        dpi=120,
                    )
                plt.close(fig)

        pdf.infodict().update({
            'Title': 'IC8 age breakdowns by disease',
            'Subject': 'Comparison of IC and CC_2022 age profiles',
            'Author': 'The Global Fund model code pipeline',
        })


if __name__ == '__main__':
    write_age_breakdown_plots(
        age_data,
        get_root_path() / 'outputs' / 'ic8_age_breakdown_by_disease.pdf',
    )
