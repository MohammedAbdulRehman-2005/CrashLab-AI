"""Curated, versioned RBI Master Direction Regulatory Registry.

Source: Reserve Bank of India — Master Direction – Credit Card and Debit Card –
Issuance and Conduct Directions, 2022 (RBI/2022-23/92, DoR.AUT.REC.No.27/24.01.041/2022-23),
issued April 21, 2022, effective July 1, 2022, as amended on March 7, 2024
(RBI/2023-24/132, DOR.RAUG.AUT.REC.No.81/24.01.041/2023-24).

Every rule carries an official rbi.org.in URL, exact paragraph reference, effective date,
scope, preconditions/exceptions, and explicit required evidence fields.
Never invent regulations; missing evidence always yields insufficient_evidence.
"""

from __future__ import annotations

from datetime import date

from backend.schemas.charge_verification import ChargeType, RbiRegulatoryRule

REGISTRY_VERSION = "2024.03.07-rbi-md-v1"

RBI_MASTER_DIRECTION_URL = "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12300"
RBI_MARCH_2024_AMENDMENT_URL = (
    "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=12620&Mode=0"
)
DIRECTION_NAME = (
    "Master Direction – Credit Card and Debit Card – Issuance and Conduct Directions, 2022 "
    "(Updated March 7, 2024)"
)

STANDARD_ISSUER_CATEGORIES = [
    "scheduled_commercial_bank_or_card_issuer",
    "scheduled_commercial_bank",
    "nbfc_credit_card_issuer",
]

EXCLUDED_CREDIT_CARD_ISSUERS = [
    "payments_bank",
    "state_cooperative_bank",
    "district_central_cooperative_bank",
]

RBI_REGULATORY_RULES: tuple[RbiRegulatoryRule, ...] = (
    RbiRegulatoryRule(
        rbi_rule_id="rbi_md_2022_para_6a_kfs_mitc",
        title="Mandatory Key Fact Statement (KFS), MITC Disclosure & Card Activation Consent",
        direction_name=DIRECTION_NAME,
        circular_reference="RBI/2022-23/92 (DoR.AUT.REC.No.27/24.01.041/2022-23)",
        paragraph_reference="Para 6(a)(vi) & Para 6(b)",
        official_source_url=RBI_MASTER_DIRECTION_URL,
        effective_date=date(2022, 7, 1),
        amendment_date=date(2024, 3, 7),
        applicable_issuer_categories=STANDARD_ISSUER_CATEGORIES,
        excluded_issuer_categories=EXCLUDED_CREDIT_CARD_ISSUERS,
        applicable_products=["credit_card"],
        applicable_charge_types=[
            ChargeType.JOINING_FEE,
            ChargeType.RENEWAL_FEE,
            ChargeType.ANNUAL_FEE_WAIVER,
        ],
        summary=(
            "Card-issuers must provide a one-page Key Fact Statement (KFS) and Most Important "
            "Terms and Conditions (MITC) clearly disclosing fees, interest rates, and charges. "
            "If a card is not activated by the customer within 30 days of issuance, OTP-based "
            "consent is required; otherwise the card must be closed within 7 working days at no cost."
        ),
        preconditions=[
            "Applies to credit cards issued by Scheduled Banks (excluding Payments/StCB/DCCB) and NBFC card-issuers.",
            "Activation consent requirement applies from October 1, 2022 onward for unactivated cards.",
        ],
        exceptions=[
            "Renewal/replacement of an existing active credit card requested or consented to by the cardholder.",
            "Customer-initiated activation via PIN generation, transaction usage, or explicit OTP confirmation.",
        ],
        required_evidence_fields=["prior_kfs_or_mitc_disclosed", "card_activated_by_customer"],
        assessment_criteria=(
            "Flag potential_inconsistency if KFS/MITC was not disclosed prior to fee levy OR if a fee "
            "was levied on a card unactivated for >30 days without customer activation/OTP consent."
        ),
    ),
    RbiRegulatoryRule(
        rbi_rule_id="rbi_md_2022_para_8a_closure",
        title="Credit Card Closure Timeline (7 Working Days) & Delay Compensation",
        direction_name=DIRECTION_NAME,
        circular_reference="RBI/2023-24/132 (DOR.RAUG.AUT.REC.No.81/24.01.041/2023-24)",
        paragraph_reference="Para 8(a)",
        official_source_url=RBI_MARCH_2024_AMENDMENT_URL,
        effective_date=date(2022, 7, 1),
        amendment_date=date(2024, 3, 7),
        applicable_issuer_categories=STANDARD_ISSUER_CATEGORIES,
        excluded_issuer_categories=EXCLUDED_CREDIT_CARD_ISSUERS,
        applicable_products=["credit_card"],
        applicable_charge_types=[ChargeType.RENEWAL_FEE],
        summary=(
            "Card-issuers must honor a cardholder's request to close a credit card within "
            "7 working days, subject to payment of all dues. Failure to close within 7 working days "
            "attracts a penalty of ₹500 per calendar day of delay payable to the cardholder."
        ),
        preconditions=[
            "Cardholder submitted a formal closure request through an authorized channel.",
            "All outstanding dues on the credit card account are settled.",
        ],
        exceptions=[
            "Not applicable while genuine unpaid dues remain outstanding on the card account.",
            "Timeline counts working days, excluding bank holidays.",
        ],
        required_evidence_fields=["closure_request_days_elapsed", "dues_cleared_for_closure"],
        assessment_criteria=(
            "Flag potential_inconsistency if dues_cleared_for_closure is True and "
            "closure_request_days_elapsed exceeds 7 working days."
        ),
    ),
    RbiRegulatoryRule(
        rbi_rule_id="rbi_md_2022_para_9b_ii_no_capitalization",
        title="Prohibition on Capitalization of Unpaid Charges, Levies, or Taxes",
        direction_name=DIRECTION_NAME,
        circular_reference="RBI/2022-23/92 (DoR.AUT.REC.No.27/24.01.041/2022-23)",
        paragraph_reference="Para 9(b)(ii)",
        official_source_url=RBI_MASTER_DIRECTION_URL,
        effective_date=date(2022, 7, 1),
        amendment_date=date(2024, 3, 7),
        applicable_issuer_categories=STANDARD_ISSUER_CATEGORIES,
        excluded_issuer_categories=EXCLUDED_CREDIT_CARD_ISSUERS,
        applicable_products=["credit_card"],
        applicable_charge_types=[
            ChargeType.INTEREST_REVOLVING_CHARGE,
            ChargeType.LATE_PAYMENT_FEE,
        ],
        summary=(
            "Card-issuers shall not capitalize unpaid charges, levies, or taxes for charging "
            "or compounding of interest."
        ),
        preconditions=[
            "Applies to interest computation on revolving or overdue credit card balances.",
        ],
        exceptions=[
            "Standard finance charges levied solely on unpaid retail or cash advance principal.",
        ],
        required_evidence_fields=["interest_charged_on_unpaid_taxes_or_penalties"],
        assessment_criteria=(
            "Flag potential_inconsistency if statement evidence indicates interest was compounded "
            "on unpaid GST, taxes, or penal charges; abstain if statement breakdown is unavailable."
        ),
    ),
    RbiRegulatoryRule(
        rbi_rule_id="rbi_md_2022_para_9b_iii_mad_warning",
        title="Minimum Amount Due (MAD) Disclosure & Loss of Interest-Free Period Clarity",
        direction_name=DIRECTION_NAME,
        circular_reference="RBI/2023-24/132 (DOR.RAUG.AUT.REC.No.81/24.01.041/2023-24)",
        paragraph_reference="Para 9(b)(iii)",
        official_source_url=RBI_MARCH_2024_AMENDMENT_URL,
        effective_date=date(2022, 7, 1),
        amendment_date=date(2024, 3, 7),
        applicable_issuer_categories=STANDARD_ISSUER_CATEGORIES,
        excluded_issuer_categories=EXCLUDED_CREDIT_CARD_ISSUERS,
        applicable_products=["credit_card"],
        applicable_charge_types=[
            ChargeType.INTEREST_REVOLVING_CHARGE,
            ChargeType.LATE_PAYMENT_FEE,
        ],
        summary=(
            "Billing statements must prominently warn that paying only the Minimum Amount Due "
            "stretches repayment over months/years with compounded interest, and MITC must clearly "
            "explain when the interest-free credit period is suspended on partial payment."
        ),
        preconditions=[
            "Applies to credit card MITC disclosures and monthly billing statements.",
        ],
        exceptions=[
            "Cardholders who pay the full Total Amount Due on or before the payment due date.",
        ],
        required_evidence_fields=["verified_contract_mad_and_interest_clauses"],
        assessment_criteria=(
            "Check whether the verified contract discloses both Minimum Amount Due and interest rate "
            "terms (including methodology/grace period); mark insufficient_evidence if no verified report is attached."
        ),
    ),
    RbiRegulatoryRule(
        rbi_rule_id="rbi_md_2022_para_9b_v_grace_3days",
        title="Three-Day Past-Due Cushion Before Late Payment Charges or CIC Reporting",
        direction_name=DIRECTION_NAME,
        circular_reference="RBI/2022-23/92 (DoR.AUT.REC.No.27/24.01.041/2022-23)",
        paragraph_reference="Para 9(b)(v)",
        official_source_url=RBI_MASTER_DIRECTION_URL,
        effective_date=date(2022, 7, 1),
        amendment_date=date(2024, 3, 7),
        applicable_issuer_categories=STANDARD_ISSUER_CATEGORIES,
        excluded_issuer_categories=EXCLUDED_CREDIT_CARD_ISSUERS,
        applicable_products=["credit_card"],
        applicable_charge_types=[ChargeType.LATE_PAYMENT_FEE],
        summary=(
            "Card-issuers shall report a credit card account as 'past due' to Credit Information "
            "Companies (CICs) or levy penal charges such as late payment fees ONLY when the account "
            "remains past due for more than three days after the payment due date."
        ),
        preconditions=[
            "Requires exact payment due date and actual payment credit date (or fee assessment date).",
        ],
        exceptions=[
            "Interest-free credit period may still be lost if payment is made after the due date even within 3 days.",
            "Clearing delays from unauthorized third-party payment modes may affect actual credit date.",
        ],
        required_evidence_fields=[
            "payment_due_date",
            "payment_credit_date_or_fee_assessment_date",
            "reported_charge_inr",
        ],
        assessment_criteria=(
            "If late payment fee > 0 was levied when payment was credited within <= 3 days after "
            "payment_due_date (or CIC past-due reporting occurred at <= 3 days), flag potential_inconsistency."
        ),
    ),
    RbiRegulatoryRule(
        rbi_rule_id="rbi_md_2022_para_9b_vi_adjusted_outstanding",
        title="Late Payment Charges & Interest Limited to Adjusted Outstanding Balance",
        direction_name=DIRECTION_NAME,
        circular_reference="RBI/2023-24/132 (DOR.RAUG.AUT.REC.No.81/24.01.041/2023-24)",
        paragraph_reference="Para 9(b)(vi)",
        official_source_url=RBI_MARCH_2024_AMENDMENT_URL,
        effective_date=date(2022, 7, 1),
        amendment_date=date(2024, 3, 7),
        applicable_issuer_categories=STANDARD_ISSUER_CATEGORIES,
        excluded_issuer_categories=EXCLUDED_CREDIT_CARD_ISSUERS,
        applicable_products=["credit_card"],
        applicable_charge_types=[
            ChargeType.LATE_PAYMENT_FEE,
            ChargeType.INTEREST_REVOLVING_CHARGE,
        ],
        summary=(
            "Late payment charges and finance charges shall be levied only on the outstanding "
            "amount after the due date (adjusted for payments, refunds, or reversed transactions "
            "credited before/on cutoff), and NOT on the original total amount due."
        ),
        preconditions=[
            "Requires statement outstanding balance, credited partial payment amount, reported charge, and expected charge on adjusted balance.",
        ],
        exceptions=[
            "Payments credited after the billing cutoff or bounced/reversed payments do not reduce adjusted outstanding.",
        ],
        required_evidence_fields=[
            "outstanding_balance_inr",
            "payment_amount_inr",
            "reported_charge_inr",
            "expected_charge_inr",
        ],
        assessment_criteria=(
            "When a partial payment was credited (0 < payment < outstanding) and reported_charge_inr "
            "exceeds the expected contractual charge computed on adjusted outstanding, flag potential_inconsistency."
        ),
    ),
    RbiRegulatoryRule(
        rbi_rule_id="rbi_md_2022_para_9d_change_notice",
        title="One-Month Prior Notice for Upward Fee Revisions or Adverse Term Changes",
        direction_name=DIRECTION_NAME,
        circular_reference="RBI/2022-23/92 (DoR.AUT.REC.No.27/24.01.041/2022-23)",
        paragraph_reference="Para 9(d)",
        official_source_url=RBI_MASTER_DIRECTION_URL,
        effective_date=date(2022, 7, 1),
        amendment_date=date(2024, 3, 7),
        applicable_issuer_categories=STANDARD_ISSUER_CATEGORIES,
        excluded_issuer_categories=EXCLUDED_CREDIT_CARD_ISSUERS,
        applicable_products=["credit_card"],
        applicable_charge_types=[
            ChargeType.JOINING_FEE,
            ChargeType.RENEWAL_FEE,
            ChargeType.LATE_PAYMENT_FEE,
            ChargeType.FOREX_DCC_FEE,
            ChargeType.CASH_ADVANCE_FEE,
            ChargeType.INTEREST_REVOLVING_CHARGE,
        ],
        summary=(
            "Changes in charges (other than interest) may be made only with prospective effect "
            "giving notice of at least one month (30 days), allowing the cardholder to close the "
            "card without extra cost if they do not accept the revised terms."
        ),
        preconditions=[
            "Applies to prospective upward revisions in credit card fees or adverse changes in terms.",
        ],
        exceptions=[
            "Statutory changes in government taxes (such as GST) are governed by tax law rather than issuer notice.",
            "Downward fee reductions or promotional waivers beneficial to the cardholder.",
        ],
        required_evidence_fields=["notice_days_given"],
        assessment_criteria=(
            "Flag potential_inconsistency if notice_days_given < 30 days for a revised fee schedule; "
            "mark insufficient_evidence if notice_days_given is unknown."
        ),
    ),
    RbiRegulatoryRule(
        rbi_rule_id="rbi_md_2022_para_10a_fortnight_notice",
        title="Prompt Statement Dispatch Ensuring At Least One Fortnight (14 Days) to Pay",
        direction_name=DIRECTION_NAME,
        circular_reference="RBI/2022-23/92 (DoR.AUT.REC.No.27/24.01.041/2022-23)",
        paragraph_reference="Para 10(a)",
        official_source_url=RBI_MASTER_DIRECTION_URL,
        effective_date=date(2022, 7, 1),
        amendment_date=date(2024, 3, 7),
        applicable_issuer_categories=STANDARD_ISSUER_CATEGORIES,
        excluded_issuer_categories=EXCLUDED_CREDIT_CARD_ISSUERS,
        applicable_products=["credit_card"],
        applicable_charge_types=[
            ChargeType.LATE_PAYMENT_FEE,
            ChargeType.INTEREST_REVOLVING_CHARGE,
        ],
        summary=(
            "Card-issuers shall ensure that bills/statements are dispatched promptly so that the "
            "cardholder gets a reasonable period of at least one fortnight (14 days) to make payment "
            "before interest begins to accrue."
        ),
        preconditions=[
            "Requires both statement_date and payment_due_date from the billing cycle.",
        ],
        exceptions=[
            "Customer-requested billing cycle transition month where pro-rata statement dates may differ.",
        ],
        required_evidence_fields=["statement_date", "payment_due_date"],
        assessment_criteria=(
            "Compute (payment_due_date - statement_date).days; if < 14 days, flag potential_inconsistency."
        ),
    ),
    RbiRegulatoryRule(
        rbi_rule_id="rbi_md_2022_para_10d_billing_cycle",
        title="Cardholder Option to Modify Credit Card Billing Cycle",
        direction_name=DIRECTION_NAME,
        circular_reference="RBI/2023-24/132 (DOR.RAUG.AUT.REC.No.81/24.01.041/2023-24)",
        paragraph_reference="Para 10(d)",
        official_source_url=RBI_MARCH_2024_AMENDMENT_URL,
        effective_date=date(2022, 7, 1),
        amendment_date=date(2024, 3, 7),
        applicable_issuer_categories=STANDARD_ISSUER_CATEGORIES,
        excluded_issuer_categories=EXCLUDED_CREDIT_CARD_ISSUERS,
        applicable_products=["credit_card"],
        applicable_charge_types=[ChargeType.LATE_PAYMENT_FEE],
        summary=(
            "Card-issuers must provide cardholders a one-time option to modify the billing cycle "
            "of their credit card as per their convenience."
        ),
        preconditions=[
            "Cardholder explicitly requested a billing cycle modification.",
        ],
        exceptions=[
            "Repeat modification requests beyond the issuer's permitted frequency once the one-time option is availed.",
            "Accounts with pending overdue/unsettled balances where issuer policy requires clearing dues first.",
        ],
        required_evidence_fields=[
            "billing_cycle_modification_requested",
            "billing_cycle_modification_honored",
        ],
        assessment_criteria=(
            "Flag potential_inconsistency if billing_cycle_modification_requested is True and "
            "billing_cycle_modification_honored is False."
        ),
    ),
    RbiRegulatoryRule(
        rbi_rule_id="rbi_md_2022_para_12b_cic_intimation",
        title="Prior Customer Intimation Before Reporting Default to Credit Information Companies",
        direction_name=DIRECTION_NAME,
        circular_reference="RBI/2022-23/92 (DoR.AUT.REC.No.27/24.01.041/2022-23)",
        paragraph_reference="Para 12(b)",
        official_source_url=RBI_MASTER_DIRECTION_URL,
        effective_date=date(2022, 7, 1),
        amendment_date=date(2024, 3, 7),
        applicable_issuer_categories=STANDARD_ISSUER_CATEGORIES,
        excluded_issuer_categories=EXCLUDED_CREDIT_CARD_ISSUERS,
        applicable_products=["credit_card"],
        applicable_charge_types=[ChargeType.LATE_PAYMENT_FEE],
        summary=(
            "Before reporting default status of a credit cardholder to a Credit Information Company "
            "(CIC), the card-issuer must adhere to a Board-approved procedure including prior "
            "intimation to the cardholder."
        ),
        preconditions=[
            "Applies when a credit card account is reported as past-due/default to a CIC.",
        ],
        exceptions=[
            "Routine monthly reporting of active, current, non-default accounts.",
        ],
        required_evidence_fields=["past_due_days_reported_to_cic", "prior_cic_intimation_sent"],
        assessment_criteria=(
            "Flag potential_inconsistency if account was reported past-due to a CIC at <= 3 days past due "
            "or without prior customer intimation."
        ),
    ),
)


def list_rbi_rules(charge_type: ChargeType | None = None) -> list[RbiRegulatoryRule]:
    """Return all curated RBI rules, optionally filtered to a charge type."""
    if charge_type is None:
        return list(RBI_REGULATORY_RULES)
    return [r for r in RBI_REGULATORY_RULES if charge_type in r.applicable_charge_types]
