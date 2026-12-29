"""Dynamic non-identifying charge-type metadata and input schema catalog.

PURE PYTHON — ZERO eval(), exec(), or binary float arithmetic.
Defines canonical mappings from ChargeType to RuleType, CostHorizon, financial
direction ('charge' vs 'benefit'), and user-facing input field descriptors.
"""

from __future__ import annotations

from typing import Literal

from backend.schemas.charge_verification import (
    ChargeFieldDescriptor,
    ChargeType,
    ChargeTypeSchemaResponse,
    CostHorizon,
)
from backend.schemas.common import CardType
from backend.schemas.rules import RuleType

_FieldKind = Literal["decimal_inr", "date", "integer", "boolean", "string"]
_FieldSpec = tuple[str, str, _FieldKind, str, bool, str | None, str | None]

CHARGE_TYPE_TO_RULE_TYPE: dict[ChargeType, RuleType] = {
    ChargeType.JOINING_FEE: RuleType.JOINING_FEE,
    ChargeType.RENEWAL_FEE: RuleType.RENEWAL_FEE,
    ChargeType.ANNUAL_FEE_WAIVER: RuleType.ANNUAL_FEE_WAIVER,
    ChargeType.LATE_PAYMENT_FEE: RuleType.LATE_FEE_SLAB,
    ChargeType.FOREX_DCC_FEE: RuleType.FOREIGN_TRANSACTION_FEE,
    ChargeType.CASH_ADVANCE_FEE: RuleType.CASH_ADVANCE_CHARGE,
    ChargeType.CASHBACK_CAP_EXCLUSION: RuleType.CASHBACK_LIMIT,
    ChargeType.INTEREST_REVOLVING_CHARGE: RuleType.INTEREST_RATE,
    ChargeType.DEBIT_AMC: RuleType.DEBIT_AMC,
    ChargeType.ATM_WITHDRAWAL_FEE: RuleType.ATM_WITHDRAWAL_FEE,
    ChargeType.CARD_REPLACEMENT_FEE: RuleType.CARD_REPLACEMENT_FEE,
}

CHARGE_TYPE_COST_HORIZON: dict[ChargeType, CostHorizon] = {
    ChargeType.JOINING_FEE: CostHorizon.FIRST_YEAR,
    ChargeType.RENEWAL_FEE: CostHorizon.SUBSEQUENT_YEAR,
    ChargeType.ANNUAL_FEE_WAIVER: CostHorizon.ANNUAL,
    ChargeType.LATE_PAYMENT_FEE: CostHorizon.ONE_TIME,
    ChargeType.FOREX_DCC_FEE: CostHorizon.ONE_TIME,
    ChargeType.CASH_ADVANCE_FEE: CostHorizon.ONE_TIME,
    ChargeType.CASHBACK_CAP_EXCLUSION: CostHorizon.MONTHLY_RECURRING,
    ChargeType.INTEREST_REVOLVING_CHARGE: CostHorizon.MONTHLY_RECURRING,
    ChargeType.DEBIT_AMC: CostHorizon.ANNUAL,
    ChargeType.ATM_WITHDRAWAL_FEE: CostHorizon.ONE_TIME,
    ChargeType.CARD_REPLACEMENT_FEE: CostHorizon.ONE_TIME,
}

CHARGE_TYPE_FINANCIAL_DIRECTION: dict[ChargeType, Literal["charge", "benefit"]] = {
    ChargeType.JOINING_FEE: "charge",
    ChargeType.RENEWAL_FEE: "charge",
    ChargeType.ANNUAL_FEE_WAIVER: "charge",
    ChargeType.LATE_PAYMENT_FEE: "charge",
    ChargeType.FOREX_DCC_FEE: "charge",
    ChargeType.CASH_ADVANCE_FEE: "charge",
    ChargeType.CASHBACK_CAP_EXCLUSION: "benefit",
    ChargeType.INTEREST_REVOLVING_CHARGE: "charge",
    ChargeType.DEBIT_AMC: "charge",
    ChargeType.ATM_WITHDRAWAL_FEE: "charge",
    ChargeType.CARD_REPLACEMENT_FEE: "charge",
}

CHARGE_TYPE_CARD_TYPES: dict[ChargeType, list[CardType]] = {
    ChargeType.JOINING_FEE: ["credit"],
    ChargeType.RENEWAL_FEE: ["credit"],
    ChargeType.ANNUAL_FEE_WAIVER: ["credit"],
    ChargeType.LATE_PAYMENT_FEE: ["credit"],
    ChargeType.FOREX_DCC_FEE: ["credit", "debit"],
    ChargeType.CASH_ADVANCE_FEE: ["credit"],
    ChargeType.CASHBACK_CAP_EXCLUSION: ["credit"],
    ChargeType.INTEREST_REVOLVING_CHARGE: ["credit"],
    ChargeType.DEBIT_AMC: ["debit"],
    ChargeType.ATM_WITHDRAWAL_FEE: ["debit"],
    ChargeType.CARD_REPLACEMENT_FEE: ["credit", "debit"],
}

_COMMON_REPORTED: _FieldSpec = (
    "reported_amount_inr", "Reported Charge / Credited Amount (INR)", "decimal_inr",
    "Exact INR amount billed (or cashback credited) on your statement.", True, "INR", "1003.00",
)
_COMMON_TAX: _FieldSpec = (
    "tax_included", "Reported Amount Includes GST", "boolean",
    "Toggle off if comparing the pre-GST base charge shown on the statement.", True, None, None,
)
_COMMON_DATE: _FieldSpec = (
    "fee_assessment_date", "Charge / Transaction Date", "date",
    "Date the charge was levied or transaction posted; used for historical contract version matching.",
    True, None, "2025-06-15",
)

_SCHEMA_SPECS: dict[ChargeType, tuple[str, str, list[_FieldSpec]]] = {
    ChargeType.JOINING_FEE: (
        "Joining Fee (First Year)",
        "Verify one-time / first-year joining fee including applicable GST and any spend-based reversal.",
        [
            _COMMON_REPORTED, _COMMON_TAX, _COMMON_DATE,
            ("card_membership_year", "Card Membership Year", "integer",
             "1 for first-year joining fee; >=2 should be checked as Renewal Fee.", False, None, "1"),
            ("credit_limit_inr", "Sanctioned Credit Limit (INR)", "decimal_inr",
             "Only needed if the card contract specifies joining fee as a percentage of credit limit.", False, "INR", None),
            ("spend_within_window_inr", "Eligible Spend in Reversal Window (INR)", "decimal_inr",
             "Optional spend made within the contractual joining-fee reversal window.", False, "INR", None),
            ("days_since_issuance", "Days Since Card Issuance", "integer",
             "Optional days elapsed since issuance for reversal window / activation checks.", False, "days", None),
        ],
    ),
    ChargeType.RENEWAL_FEE: (
        "Renewal Fee (Subsequent Years)",
        "Verify annual renewal membership fee, GST, and whether your preceding-year retail spend qualified for a waiver.",
        [
            _COMMON_REPORTED, _COMMON_TAX, _COMMON_DATE,
            ("annual_spend_inr", "Preceding-Year Total Spend (INR)", "decimal_inr",
             "Provide to automatically check verified annual fee waiver thresholds.", False, "INR", "165000.00"),
            ("excluded_spend_inr", "Excluded Spend (Rent/Wallet/Fuel/etc.) (INR)", "decimal_inr",
             "Spend in categories excluded from waiver eligibility.", False, "INR", "0.00"),
            ("notice_days_given", "Advance Notice Days for Fee Revision", "integer",
             "Optional: days of advance notice received if the renewal fee increased (RBI Para 9(d) check).", False, "days", None),
        ],
    ),
    ChargeType.ANNUAL_FEE_WAIVER: (
        "Annual Fee Waiver Eligibility",
        "Verify whether annual eligible spend met the contractual waiver threshold and whether a billed fee should have been waived.",
        [
            _COMMON_REPORTED, _COMMON_TAX, _COMMON_DATE,
            ("annual_spend_inr", "Preceding-Year Spend (INR)", "decimal_inr",
             "Total card spend in the qualifying membership year.", True, "INR", "160000.00"),
            ("excluded_spend_inr", "Excluded Category Spend (INR)", "decimal_inr",
             "Portion of spend in excluded categories (e.g., rent, wallet load, fuel).", False, "INR", "0.00"),
            ("transaction_category", "Primary Spend Category (Optional)", "string",
             "Check if a specific spend category is excluded from waiver calculation.", False, None, "retail"),
        ],
    ),
    ChargeType.LATE_PAYMENT_FEE: (
        "Late Payment Fee",
        "Verify late payment fee slab boundaries, RBI 3-day past-due cushion, partial payments on adjusted outstanding, and GST.",
        [
            _COMMON_REPORTED, _COMMON_TAX, _COMMON_DATE,
            ("outstanding_balance_inr", "Statement Total Amount Due (INR)", "decimal_inr",
             "Statement balance used to determine the applicable late payment slab.", True, "INR", "8000.00"),
            ("statement_date", "Statement Date", "date",
             "Billing statement date (used for RBI Para 10(a) 14-day payment window check).", False, None, "2025-05-20"),
            ("payment_due_date", "Payment Due Date", "date",
             "Due date shown on statement (used for contractual grace days & RBI Para 9(b)(v) 3-day check).", False, None, "2025-06-09"),
            ("payment_amount_inr", "Payment Credited Amount (INR)", "decimal_inr",
             "Any partial or full payment credited; checks MAD and adjusted outstanding (RBI Para 9(b)(vi)).", False, "INR", "2000.00"),
            ("payment_credit_date", "Payment Credit Date", "date",
             "Date payment credited to the card account.", False, None, "2025-06-14"),
            ("minimum_amount_due_inr", "Minimum Amount Due (INR)", "decimal_inr",
             "Statement MAD (auto-computed if verified MAD rule exists in the contract).", False, "INR", None),
            ("missed_payment_cycles", "Consecutive Missed Cycles", "integer",
             "Leave 1 for single cycle; >1 requires per-cycle balances in cycle_balances_inr.", False, None, "1"),
        ],
    ),
    ChargeType.FOREX_DCC_FEE: (
        "Foreign Currency / DCC Markup Fee",
        "Verify international foreign currency markup or Dynamic Currency Conversion (DCC) fee plus GST.",
        [
            _COMMON_REPORTED, _COMMON_TAX, _COMMON_DATE,
            ("transaction_amount_inr", "Foreign / Cross-Border Transaction Amount (INR)", "decimal_inr",
             "INR billed value of the international transaction before markup fee.", True, "INR", "25000.00"),
            ("is_dcc_transaction", "Dynamic Currency Conversion (DCC) in INR", "boolean",
             "Enable if an overseas merchant billed the transaction in INR via DCC.", False, None, None),
        ],
    ),
    ChargeType.CASH_ADVANCE_FEE: (
        "Cash Advance / ATM Withdrawal Fee",
        "Verify ATM cash withdrawal percentage fee, contractual minimum/maximum floor/cap, and GST.",
        [
            _COMMON_REPORTED, _COMMON_TAX, _COMMON_DATE,
            ("transaction_amount_inr", "Cash Withdrawal Amount (INR)", "decimal_inr",
             "Principal amount withdrawn at ATM.", True, "INR", "10000.00"),
        ],
    ),
    ChargeType.CASHBACK_CAP_EXCLUSION: (
        "Cashback Cap & Category Exclusion",
        "Verify expected cashback credit against verified rate, monthly/cycle cap, prior-period cashback, and excluded categories.",
        [
            ("reported_amount_inr", "Actual Cashback Credited (INR)", "decimal_inr",
             "Cashback amount actually credited on your statement for this spend.", True, "INR", "500.00"),
            _COMMON_DATE,
            ("transaction_amount_inr", "Spend Amount (INR)", "decimal_inr",
             "Transaction or category spend amount being verified.", True, "INR", "20000.00"),
            ("transaction_category", "Merchant / Spend Category", "string",
             "e.g., online, general, rent, wallet, fuel, government (checks exclusions).", False, None, "online"),
            ("prior_period_cashback_inr", "Cashback Already Earned Earlier in Cycle (INR)", "decimal_inr",
             "Optional cashback already credited earlier in the same billing period.", False, "INR", "0.00"),
        ],
    ),
    ChargeType.INTEREST_REVOLVING_CHARGE: (
        "Revolving Finance / Interest Charge",
        "Verify daily reducing balance finance charges, GST, interest-free grace eligibility, and RBI Para 9(b)(ii) non-capitalization.",
        [
            _COMMON_REPORTED, _COMMON_TAX, _COMMON_DATE,
            ("outstanding_balance_inr", "Revolved Principal Balance (INR)", "decimal_inr",
             "Unpaid principal balance subject to finance charges.", True, "INR", "20000.00"),
            ("revolving_days", "Days Balance Revolved", "integer",
             "Exact number of calendar days finance charge accrued.", True, "days", "30"),
            ("previous_cycle_paid_in_full", "Previous Statement Paid in Full", "boolean",
             "True if prior cycle balance was paid in full on time (checks interest-free grace period).", False, None, None),
            ("interest_charged_on_unpaid_taxes_or_penalties", "Interest Levied on Unpaid GST/Penalties?", "boolean",
             "Optional: indicate if statement shows interest compounded on unpaid tax/fees (RBI Para 9(b)(ii)).", False, None, None),
        ],
    ),
    ChargeType.DEBIT_AMC: (
        "Debit Card Annual Maintenance / Issuance Fee",
        "Verify debit card annual maintenance or issuance fee, GST, and optional annual spend or MAB waiver eligibility.",
        [
            _COMMON_REPORTED, _COMMON_TAX, _COMMON_DATE,
            ("annual_spend_inr", "Annual Debit Card Spend (INR)", "decimal_inr",
             "Optional annual POS/online spend for fee waiver checks.", False, "INR", "100000.00"),
            ("monthly_average_balance_inr", "Monthly Average Balance (MAB) (INR)", "decimal_inr",
             "Optional savings account MAB for balance-linked AMC waivers.", False, "INR", "25000.00"),
        ],
    ),
    ChargeType.ATM_WITHDRAWAL_FEE: (
        "ATM Cash Withdrawal Fee (Debit Card)",
        "Verify debit card ATM withdrawal fee against free monthly allowance, own-bank vs other-bank scope, metro/non-metro tier, and GST.",
        [
            _COMMON_REPORTED, _COMMON_TAX, _COMMON_DATE,
            ("monthly_atm_tx_count", "Monthly ATM Transaction Count", "integer",
             "Total ATM transactions in the billing month (used to check free monthly allowance).", True, "tx", "6"),
            ("atm_network_scope", "ATM Network Scope", "string",
             "Optional: own_bank, other_bank, international, or any.", False, None, "other_bank"),
            ("location_tier", "City / Location Tier", "string",
             "Optional: metro, non_metro, or any.", False, None, "metro"),
            ("transaction_amount_inr", "Withdrawal Amount (INR)", "decimal_inr",
             "Required only if the schedule specifies a percentage-based ATM fee.", False, "INR", "5000.00"),
        ],
    ),
    ChargeType.CARD_REPLACEMENT_FEE: (
        "Card Replacement / Re-issuance Fee",
        "Verify physical credit or debit card replacement or re-issuance fee plus applicable GST.",
        [
            _COMMON_REPORTED, _COMMON_TAX, _COMMON_DATE,
        ],
    ),
}


def _to_descriptor(spec: _FieldSpec) -> ChargeFieldDescriptor:
    name, label, ftype, help_text, req, unit, placeholder = spec
    return ChargeFieldDescriptor(
        field_name=name,
        label=label,
        field_type=ftype,
        required=req,
        help_text=help_text,
        unit=unit,
        placeholder=placeholder,
    )


def get_charge_type_schema(charge_type: ChargeType) -> ChargeTypeSchemaResponse:
    """Return dynamic, non-identifying input field metadata for a charge_type."""
    title, description, specs = _SCHEMA_SPECS[charge_type]
    return ChargeTypeSchemaResponse(
        charge_type=charge_type,
        card_types=list(CHARGE_TYPE_CARD_TYPES[charge_type]),
        financial_direction=CHARGE_TYPE_FINANCIAL_DIRECTION[charge_type],
        title=title,
        description=description,
        cost_horizon=CHARGE_TYPE_COST_HORIZON[charge_type],
        mapped_rule_type=CHARGE_TYPE_TO_RULE_TYPE[charge_type],
        fields=[_to_descriptor(s) for s in specs],
    )


def list_charge_type_schemas() -> list[ChargeTypeSchemaResponse]:
    """Return input schemas for all supported charge types in enum order."""
    return [get_charge_type_schema(ct) for ct in ChargeType]
