import math
import typer

from basern.number_utils import parse_numeric_string
from typing import Annotated, NamedTuple
from basern.stack import get_func_name_with_sys, StackDump
from dataclasses import dataclass


# /// script
# dependencies = [
#    "multipledispatch",
#    "typer",
# ]
# ///

## WIP https://youtu.be/rXhaT6hicMk?t=196 for some numbers to compare!
app = typer.Typer(
    help="2026 MFJ Federal & California Tax Estimator",
    add_completion=False,
    rich_markup_mode="markdown",
    context_settings={
        "allow_extra_args": True,
        "help_option_names": ["-h", "--help", "-?"],
        "ignore_unknown_options": False,
    },
)

### prompt for social security calculations chatgpt
# Write Python code using a dataclass with integer-dollar income fields and methods for MFJ Social Security taxability.
# Both spouses are under 65 and older than 59.5.
# Design choices: Social Security input=gross; dividends=split; capital gains=separate; other income=explicit;
# precision=integer; scope=ss
# Include clear method docstrings, type hints, tests/examples, and explain tax treatment and limitations.

INF = float("inf")
FED_BRACKETS: tuple[tuple[float, float], ...] = (   # (bracket top in taxable income, rate)
    (24_800, .10), (100_800, .12), (211_400, .22), (403_550, .24),
    (512_450, .32), (768_700, .35), (INF, .37),
)
CA_BRACKETS: tuple[tuple[float, float], ...] = (   # (bracket top in taxable income, rate)
    (22_912, .01), (54_314, .02), (85_722, .04), (118_996, .06),
    (150_394, .08), (768_218, .093), (921_854, .103), (1_536_426, .113),
    (INF, .123),
)

# slots saves memory, frozen stops accidental changes. 
#   dataclass forces use by field_names ONLY
@dataclass(frozen=True, slots=True)
class TaxResult:
    fed_tax: float              # income tax, excludes NIIT
    marginal_rate_pct: float    # ordinary bracket rate, e.g. 22.0
    marginal_max_limit: float   # top of that bracket in taxable income; inf at 37%
    total_income: float         # total income which was used for calculating taxes
    taxable: float              # taxable income after deductions
    niit_tax: float  
    agi: float                  # adjusted gross income
    pref_taxable: float         # taxable amount at preferred LTCG and QualDiv rates

@dataclass(frozen=True, slots=True)
class CATaxResult:
    ca_tax: float               # total CA income tax, including the 1% surcharge
    marginal_rate_pct: float    # rate on the next dollar, e.g. 9.3 (10.3 once over $1M, etc.)
    marginal_max_limit: float   # top of that bracket in taxable income; inf at 12.3%
    total_income: float         # total income which was used for calculating taxes
    taxable: float              # taxable income after deductions
    ca_agi: float

class BracketResult(NamedTuple):
    tax: float            # tax from applying the brackets to the income
    rate: float           # rate of the bracket the last dollar falls in, e.g. 0.22
    top: float            # upper limit of that bracket; inf for the top bracket


_SSA_THRESHOLDS: dict[str, tuple[float, float]] = {
    "single": (25_000.0, 34_000.0),
    "mfj": (32_000.0, 44_000.0),
}

class TaxCalculator:
    @dataclass
    class TaxCalcCfg:
        verbosity: int = 0

        salary: float = 0.0  
        taxable_interest: float = 0.0  
        qualified_dividends: float = 0.0

        short_term_cg: float = 0.0   # short term capital gains at top tax bracket
        long_term_cg: float = 0.0  # long term capital gains - beneficial bracket
        ssa_income: float = 0.0  # social security income including disability
        retirement_dist: float = 0.0  # money taken out off retirement accounts no 10% penalty
        pretax_contributions: float = 0.0 

        rental_income: float = 0.0   # from investment properties, net after rental expenses
        business_income: float = 0.0 # any other businesses, net after biz expenses 
        bonus: float = 0.0

        brief_summary: bool = False

        # unemployment: float = 0.0 
        # other_taxable_income: float = 0.0
        # tax_exempt_interest: float = 0.0
        # social_security: float = 0.0
        # ordinary_dividends: float = 0.0
        # pension: float = 0.0
        # ira_withdrawals: float = 0.0

    # --- Main Command ---
    @staticmethod
    @app.command()
    def calculate_taxes(
        # Core inputs collected strictly as strings to prevent premature Typer errors
        salary_str: str = typer.Option("0", "--salary", "-s", show_default=False,
                                       help="Combined W-2 salary and pension income (e.g., 100k)",),
        ssa_str: str = typer.Option("0", "-ssa", "--ssa", "--social-security", show_default=False, help="Social security payments"),
        bonus_str: str = typer.Option("0", "--bonus", "-b", show_default=False, help="Bonuses, commissions, and tips"),
        interest_str: str = typer.Option("0", "--interest", "-i", show_default=False, help="Taxable bank interest and short-term dividends"),
        stcg_str: str = typer.Option("0", "--stcg", "-st", show_default=False, help="Short-Term Capital Gains (held 1 year or less)"),
        business_str: str = typer.Option("0", "--business", "-biz", show_default=False, help="Net business/freelance income"),
        rental_str: str = typer.Option("0", "-rntl", "--rental", show_default=False, help="Net rental income after expenses"),
        retirement_str: str = typer.Option("0", "--retirement", "-retr", "--retire-dist", "-dist",
            show_default=False, help="Traditional IRA / 401(k) withdrawals"),
        ltcg_str: str = typer.Option("0", "--ltcg", "-lt", show_default=False, help="Long-Term Capital Gains"),
        qualdv_str: str = typer.Option("0", "--qualdiv", "-qd", show_default=False, help="Qualified Dividends - WIP"),
        pretax_str: str = typer.Option("0", "--pretax", "-pt", show_default=False, help="Pre-tax traditional 401k/IRA/HSA contributions"),
        brief: Annotated[bool, typer.Option("-brf", "--brief", help="Brief summary, only tax lines")]=False,


        verbosity: Annotated[int, typer.Option("-v", count=True, show_default=False, 
                                               help="Set verbosity level. Allows -vvv", ), ] = 0,
        vlevel: Annotated[int, typer.Option("--verbosity", "-vrb", show_default=False,
                help="Specify a verbosity level, 1=warning, 2=info,3=debug etc.", ), ] = 0,
    ):
        """
        Estimates 2026 Federal (IRS) and California state income taxes for Married Filing Jointly (MFJ).
        """

        if vlevel > 0:
            verbosity = vlevel
        cfg: TaxCalculator.TaxCalcCfg = TaxCalculator.TaxCalcCfg()
        cfg.verbosity = verbosity
        cfg.brief_summary = brief
        try:
            # Convert all incoming strings to real floats
            cfg.salary = parse_numeric_string(salary_str, "salary", verbosity)
            cfg.ssa_income = parse_numeric_string(ssa_str, "ssa", verbosity)
            cfg.bonus = parse_numeric_string(bonus_str, "bonus", verbosity)
            cfg.taxable_interest = parse_numeric_string(interest_str, "int", verbosity)
            cfg.short_term_cg = parse_numeric_string(stcg_str, "stcg", verbosity)
            cfg.business_income = parse_numeric_string(business_str, "biz", verbosity)
            cfg.rental_income = parse_numeric_string(rental_str, "rntl", verbosity)
            cfg.retirement_dist = parse_numeric_string(retirement_str, "retr-dist", verbosity)
            cfg.long_term_cg = parse_numeric_string(ltcg_str, "ltcg", verbosity)
            cfg.pretax_contributions = parse_numeric_string(pretax_str, "pretax", verbosity)
            cfg.qualified_dividends = parse_numeric_string(qualdv_str, "qual-divs", verbosity)

            if verbosity > 0:
                print(f" after-initing', cfg=[{str(cfg)}]")
        except ValueError as e:
            typer.secho(
                f"\n❌ Error parsing inputs: {e}", fg=typer.colors.RED, bold=True
            )
            raise typer.Exit(code=1)

        func:str = get_func_name_with_sys(StackDump.CURRENT_METHOD, verbosity)
        calculator: TaxCalculator = TaxCalculator()
        fed_result: TaxResult = calculator.fed_taxes(cfg)

        if verbosity>0:
            print(f"  {func} marginal_limit={fed_result.marginal_max_limit}, agi={fed_result.agi}")

        ca_result: CATaxResult = calculator.california_taxes(cfg)

        calculator.show_results(cfg, fed_result, ca_result)

    @staticmethod
    def get_taxable_ssa_income(ssa_income: float, fed_ordinary_income: float, 
                               verbosity:int = 0, filing_status: str = 'mfj') -> float:
        """
        Taxable portion of Social Security benefits (SSDI / old-age; NOT SSI, which is never taxable).

        Args:
          ssa_income: Total income from social security (disability and old-age)
          fed_ordinary_income: Ordinary income from all sources + tax-exempt-interest + other-income (rental,biz,retirement)
          verbosity: for debugging details
        
        Returns:
          Taxable SSA income for federal purposes

        Raises:
          ValueError if not finite or None or <0 for ssa_income and fed_ordinary_income
          TypeError as appropriate
        """
        func:str = get_func_name_with_sys(StackDump.CURRENT_METHOD, verbosity)
        # !r to show representation - 'mfj ' or so
        if filing_status not in _SSA_THRESHOLDS:
            raise ValueError(f"unknown filing_status={filing_status!r}")

        if type(ssa_income) is not float:
            raise ValueError(f"ssa_income=[{ssa_income!r}] is not a float")
        if not ssa_income:
            return 0
        if not math.isfinite(ssa_income):
            raise ValueError(f"ssa_income must be finite, got {ssa_income!r}")
        if ssa_income < 0:
            raise ValueError(f"ssa_income={ssa_income!r} too low!")

        if not math.isfinite(fed_ordinary_income):
            raise ValueError(f"fed_ordinary_income must be finite, got {fed_ordinary_income!r}")      
        if fed_ordinary_income is None:
            raise ValueError("fed_ordinary_income must not be None")

        base1, base2 = _SSA_THRESHOLDS['mfj']
        provisional: float = (fed_ordinary_income or 0.0) + 0.5 * ssa_income

        if provisional <= base1:
            taxable = 0.0
        elif provisional <= base2:
            taxable = 0.5 * (provisional - base1)
        else:
            lhs: float = 0.5 * ssa_income
            rhs: float = 0.5 * (base2 - base1)
            smallest: float = min(lhs, rhs)
            if verbosity>0:
                print(f"{func} lhs={lhs}, rhs={rhs}, smallest={smallest}", flush=True)
            taxable = 0.85 * (provisional - base2) + smallest

        taxable = max(0.0, min(taxable, 0.85 * ssa_income))
        if verbosity > 0:
            print(f"{func} ssa_income={ssa_income}, provisional={provisional:,.2f} "
                f"thresholds=({base1:,.0f},{base2:,.0f}) "
                f"taxable={taxable:,.2f}", flush=True)
        return taxable




    def calc_agi(self, cfg:TaxCalcCfg) -> float:
        """AGI as used in federal_taxes (you can call this there too)."""
        func:str = get_func_name_with_sys(StackDump.CURRENT_METHOD, cfg.verbosity)
        agi = (cfg.salary + cfg.taxable_interest + cfg.qualified_dividends
                + cfg.short_term_cg + cfg.long_term_cg + cfg.retirement_dist
                + cfg.rental_income + cfg.business_income
                - cfg.pretax_contributions)
        agi += TaxCalculator.get_taxable_ssa_income(cfg.ssa_income, agi)
        return agi


    def magi_irmaa(self, cfg:TaxCalcCfg, tax_exempt_interest: float = 0.0) -> float:
        """Medicare IRMAA MAGI = AGI + tax-exempt (muni) interest.

        IRMAA uses your return from two years earlier, so 2026 MAGI sets
        2028 premiums.
        """
        return self.calc_agi(cfg) + tax_exempt_interest


    # asterisk forces usage of keyword-only parameters!.
    #  prrevents confusion among all those floats
    def magi_roth_ira(self, cfg:TaxCalcCfg, *,
                    rmds: float = 0.0,
                    ira_deduction: float = 0.0,
                    other_addbacks: float = 0.0) -> float:
        """MAGI for Roth IRA contribution eligibility.

        Args:
            roth_conversions: Taxable Roth conversions/rollovers included in
                retirement_dist. Subtracted, since they don't count here.
            rmds: Required minimum distributions included in retirement_dist.
                Also subtracted.
            ira_deduction: Portion of pretax_contributions that is a deductible
                traditional IRA contribution. Added back. Do not include 401(k)
                or HSA contributions; they are not added back.
            other_addbacks: Student loan interest deduction, foreign earned
                income exclusion, excluded savings bond interest, employer
                adoption benefits.
        """
        return (self.calc_agi(cfg) - cfg.retirement_dist - rmds
                + ira_deduction + other_addbacks)

    def fed_taxes(self, cfg: TaxCalcCfg) -> TaxResult : 
        func:str = get_func_name_with_sys(StackDump.CURRENT_METHOD, cfg.verbosity)
        # 2026 Married Filing Jointly (Rev. Proc. 2025-32)
        STD_DEDUCTION: float = 32_200
        LTCG_0_TOP: float = 98_900     # top of 0% long-term cap gains zone
        LTCG_15_TOP: float = 613_700   # top of 15% zone; 20% above
        NIIT_RATE: float = 0.038
        NIIT_THRESHOLD: float = 250_000  # MAGI threshold, not inflation-indexed

        ordinary: float = (cfg.salary + cfg.taxable_interest + cfg.short_term_cg
                        + cfg.retirement_dist + cfg.rental_income
                        + cfg.business_income)
        if cfg.verbosity>=4:
            print(f"{func} ordinary_income before ssa={ordinary}")
        ordinary += TaxCalculator.get_taxable_ssa_income(cfg.ssa_income, ordinary, 
                                                         verbosity=cfg.verbosity)
        if cfg.verbosity>=4:
            print(f"{func} ordinary_income including ssa={ordinary}", end='')
        pref: float = cfg.qualified_dividends + cfg.long_term_cg
        if cfg.verbosity>=4:
            print(f" after divs and ltcg={ordinary}, pref={pref}", flush=True)

        agi: float = self.calc_agi(cfg)

        taxable: float = max(0.0, agi - STD_DEDUCTION)
        pref_taxable: float = min(pref, taxable)
        ord_taxable: float = taxable - pref_taxable

        tax, marg_rate, marg_top = self.bracket_tax(ord_taxable, FED_BRACKETS
                                                    , verbosity=cfg.verbosity)
            
        at_0: float = max(0.0, min(pref_taxable, LTCG_0_TOP - ord_taxable))
        at_15: float = max(0.0, min(pref_taxable, LTCG_15_TOP - ord_taxable)) - at_0
        at_20: float = pref_taxable - at_0 - at_15
        tax += .15 * at_15 + .20 * at_20

        if cfg.verbosity>=4:
            print(f"{func} marginal rate={marg_rate} top={marg_top}, tax={tax}")

        nii: float = (cfg.taxable_interest + cfg.qualified_dividends
                    + cfg.short_term_cg + cfg.long_term_cg + cfg.rental_income)
        niit: float = NIIT_RATE * max(0.0, min(nii, agi - NIIT_THRESHOLD))
        tax += niit
        
        if cfg.verbosity>=4:
            print(f"{func} net_interest_income={nii}, niit={niit}")
        return TaxResult(round(tax, 2), marg_rate * 100, marg_top, agi=agi
                         , niit_tax=round(niit, 2), pref_taxable=pref_taxable
                         , total_income=ordinary+pref_taxable
                         , taxable=ord_taxable)

    def california_taxes(self, cfg: TaxCalcCfg) -> CATaxResult:
        """Estimate 2026 California resident income tax, married filing jointly.

        Args:
            inc: Same Income dataclass used by federal_taxes.

        Returns:
            CATaxResult with ca_tax, marginal_rate_pct, marginal_max_limit.

        Differences from the federal calculation:
            - Social Security is not taxed by California, so taxable_ssa is left out.
            - No preferential rate: long-term gains and qualified dividends are
            taxed as ordinary income.
            - Uses CA's much smaller standard deduction.
            - The exemption credit reduces tax after brackets (it is not a deduction).
            - Adds a 1% surcharge on taxable income over $1,000,000.

        Assumptions:
            - pretax_contributions is deducted from total income, as in federal.
            - Standard deduction only; no itemizing, other credits, or dependents.
            - Exemption credit phase-out at high income is not modeled.
        """
        func:str = get_func_name_with_sys(StackDump.CURRENT_METHOD, cfg.verbosity)
        # 2026 California, Married/RDP Filing Jointly (FTB Schedule Y, Oct 2026 Tax News)
        CA_STD_DEDUCTION: float = 11_800
        CA_EXEMPTION_CREDIT: float = 316        # joint personal exemption credit, reduces tax directly
        CA_MHS_THRESHOLD: float = 1_000_000     # Mental Health Services surcharge starts here
        CA_MHS_RATE: float = 0.01

        ca_agi: float = (cfg.salary + cfg.taxable_interest + cfg.qualified_dividends
                        + cfg.short_term_cg + cfg.long_term_cg + cfg.retirement_dist
                        + cfg.rental_income + cfg.business_income
                        - cfg.pretax_contributions)
        taxable: float = max(0.0, ca_agi - CA_STD_DEDUCTION)

        tax, marg_rate, marg_top = self.bracket_tax(taxable, CA_BRACKETS, 
                                                    verbosity=cfg.verbosity)

        # 1% Mental Health Services surcharge on taxable income over $1M
        surcharge: float = CA_MHS_RATE * max(0.0, taxable - CA_MHS_THRESHOLD)
        if taxable > CA_MHS_THRESHOLD:
            marg_rate += CA_MHS_RATE

        # Credit reduces tax directly, but can't push it below zero
        tax = max(0.0, tax - CA_EXEMPTION_CREDIT) + surcharge

        return CATaxResult(round(tax, 2), round(marg_rate * 100, 2), marg_top, ca_agi = ca_agi, 
                           total_income=ca_agi, taxable=taxable)

    Brackets = tuple[tuple[float, float], ...]   # ((bracket top, rate), ...) ascending
    

    # WIP bracket exit conditions not met
    def bracket_tax(self, taxable: float, brackets: Brackets, verbosity:int = 0) -> BracketResult:
        """Apply progressive tax brackets to taxable income.

        Args:
            taxable: Income to tax (already net of deductions), >= 0.
            brackets: Ascending (top, rate) pairs; the last top must be inf.

        Returns:
            BracketResult(tax, rate, top). rate and top describe the marginal
            bracket, i.e. the one the next dollar would be taxed in.
        """
        func:str = get_func_name_with_sys(StackDump.CALLER, verbosity)
        taxable = max(0.0, taxable)
        tax: float = 0.0
        lo: float = 0.0    # bottom of the current bracket

        for top, rate in brackets:
            if verbosity >= 44:
                print(f"{func} START, FOR {taxable}, [{top}, {rate}], tax={tax}, lo={lo}", end='')
            tax += (min(taxable, top) - lo) * rate   # slice of income in this bracket
            if taxable <= top:                       # income ends here: stop
                if verbosity >= 44:
                    print(f" ENDED - tax={tax}, lo={lo}", flush=True)
                return BracketResult(tax, rate, top)
            lo = top                                 # next bracket starts here
            if verbosity >= 44:
                print(f" bottom - tax={tax}, lo={lo}", flush=True)

        raise ValueError("last bracket top must be inf")

    def show_fed_results(self, cfg: TaxCalcCfg, fed: TaxResult) -> None:
        if cfg.verbosity > 1:
            typer.secho("\n")
        typer.secho("========== FEDERAL TAX (IRS) ==========", 
                    fg=typer.colors.GREEN, bold=True)
        typer.echo(f"Federal Taxable Ordinary:    ${fed.taxable:,.2f}")
        if not cfg.brief_summary:
            if fed.pref_taxable > 0:
                typer.echo(f"               Preferred:    ${fed.pref_taxable:,.0f}")
            typer.echo(f"Estimated Ordinary Tax:      ${fed.fed_tax:,.2f}")
        fed_tax_rate = (0.0 if fed.total_income <= 0 or fed.fed_tax <= 0 
                        else (fed.fed_tax * 100.0) / (fed.total_income))        
        typer.secho(
            f"Total Estimated Federal Tax: ${fed.fed_tax:,.2f}"
            f" ({fed_tax_rate:,.2f}%)"
            f" marginal={fed.marginal_rate_pct:,.2f}"
            # CA taxable includes, income+ltcg+qual
            f", remaining-bracket=${max(0.0, fed.marginal_max_limit - fed.taxable):,.0f}",
            bold=True,
        )
        # print(f"=={fed}")
        # print(f"\n\n")

    # WIP: add -brf or --brief to skip income summary and show only tax, no bracket lines
    def show_ca_results(self, cfg:TaxCalcCfg, ca:CATaxResult) -> None:
        if cfg.verbosity > 1:
            typer.secho("\n")
        typer.secho("========== CALIFORNIA STATE TAX ==========",
            fg=typer.colors.YELLOW, bold=True,)
        typer.echo(f"California Taxable Income:   ${ca.taxable:,.2f}")
        if not cfg.brief_summary:
            typer.echo(f"CA Marginal rate and limit:  {ca.marginal_rate_pct:,.2f}%"
                    f" and ${ca.marginal_max_limit:,.0f}")
        typer.secho(
            f"Total Estimated CA Tax:      ${ca.ca_tax:,.2f}"
            f" ({ca.marginal_rate_pct:,.2f}%)"
            f" marginal={ca.marginal_max_limit:,.2f}"
            f", remaining-bracket=${max(0.0, ca.marginal_max_limit - ca.taxable):,.0f}",
            bold=True,
        )        
        # print(f"\n  =={ca}")

    def show_results(self, cfg: TaxCalcCfg, fed: TaxResult, ca: CATaxResult) -> None:
        if cfg.verbosity > 1:
            typer.secho("\n")
        if not cfg.brief_summary:
            typer.secho("========== 2026 INCOME SUMMARY (MFJ) ==========", 
                    fg=typer.colors.CYAN, bold=True,)
            typer.echo(f"Gross Ordinary Income:        ${fed.total_income:,.2f}")
            typer.echo(f"Fed Marginal rate and limit:  {fed.marginal_rate_pct:,.2f}%"
                    + f" and ${fed.marginal_max_limit:,.0f}")
            typer.echo(f"Federal AGI:                  ${fed.agi:,.2f}")

        self.show_fed_results(cfg, fed)
        self.show_ca_results(cfg, ca)

        typer.secho("=========================================", fg=typer.colors.CYAN)
        combined_rate: float = 0.0
        # accomodate differences in calculations!
        ordinary_max = max(fed.total_income, ca.total_income)
        if fed.total_income <= 0:
            if cfg.verbosity > 0:
                print(f"Too low ordinary income={fed.total_income}")
        else:
            combined_rate = (fed.fed_tax + ca.ca_tax) / ordinary_max
        roth_str = ""
        roth_diff_str = ""
        if cfg.retirement_dist > 0:
            actual_roth:float = cfg.retirement_dist * (1 - combined_rate) 
            roth_str = f"roth+=${actual_roth:,.0f}"
            roth_diff_str = f"{actual_roth-cfg.retirement_dist:,.0f}"
        typer.secho(f"COMBINED ESTIMATED TAX:      ${fed.fed_tax + ca.ca_tax:,.2f}"
            f" ({100.0 * combined_rate:,.2f}%) {roth_str}",
            fg=typer.colors.MAGENTA, bold=True,
            nl=False if cfg.retirement_dist > 0 else True
        )
        if len(roth_diff_str or '') > 0:
            typer.secho(f" ({roth_diff_str})", fg=typer.colors.RED, bold=True)

if __name__ == "__main__":
    app()

    ###########  display results method TBD
        # # --- Output Summary Generation ---
        # if verbosity >= 1:
        #     typer.echo(
        #         f"Long-Term Capital Gains:      ${cfg.long_term_cg + cfg.qualified_dividends:,.2f}"
        #     )
        # if verbosity >= 1:
        #     typer.echo(f"Federal Taxable LTCG:        ${fed_taxable_ltcg:,.2f}")
        # if verbosity >= 2:
        #     typer.echo(f"Estimated LTCG Tax:          ${fed_ltcg_tax:,.2f}")


        # if verbosity >= 1:
        #     typer.echo(f"CA Base Progressive Tax:     ${ca_base_tax:,.2f}")
        #     typer.echo(f"CA Mental Health Surtax:     ${ca_surtax:,.2f}")

 
    ###########  display results method TBD
