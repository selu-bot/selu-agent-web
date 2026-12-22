"""Cookie and consent layers: which button closes them.

Two ways lead to the button.  A rule list names the buttons of the consent
tools most sites use, by their selectors.  For everything else the usual
words on such buttons are looked for, in German and English, inside the
layer that was recognised as a consent layer.

The refusing or necessary-only button is taken where there is one.  When
a layer only offers to accept, that is taken, unless the skill's setting
says to refuse only.
"""

# How the setting COOKIE_BANNERS is read.
REFUSE_ELSE_ACCEPT = "refuse_else_accept"
REFUSE_ONLY = "refuse_only"
OFF = "off"


def mode_of(config: dict) -> str:
    chosen = str(config.get("COOKIE_BANNERS") or "").strip().lower().replace("-", "_").replace(" ", "_")
    if chosen in ("off", "no", "never", "aus", "nein", "0", "false"):
        return OFF
    if chosen in ("refuse", "refuse_only", "reject", "ablehnen", "nur_ablehnen", "necessary"):
        return REFUSE_ONLY
    return REFUSE_ELSE_ACCEPT


RULES = [
    {
        "name": "OneTrust",
        "refuse": ["#onetrust-reject-all-handler", ".ot-pc-refuse-all-handler"],
        "accept": ["#onetrust-accept-btn-handler"],
    },
    {
        "name": "Cookiebot",
        "refuse": [
            "#CybotCookiebotDialogBodyButtonDecline",
            "#CybotCookiebotDialogBodyLevelButtonLevelOptinDeclineAll",
            "#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowallSelection",
        ],
        "accept": ["#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll", "#CybotCookiebotDialogBodyButtonAccept"],
    },
    {
        "name": "Usercentrics",
        "refuse": ['[data-testid="uc-deny-all-button"]', "button.uc-deny-button"],
        "accept": ['[data-testid="uc-accept-all-button"]'],
    },
    {
        "name": "Didomi",
        "refuse": ["#didomi-notice-disagree-button", ".didomi-continue-without-agreeing"],
        "accept": ["#didomi-notice-agree-button"],
    },
    {
        "name": "Borlabs",
        "refuse": ["a._brlbs-refuse-btn", "._brlbs-refuse-btn a", ".brlbs-btn-accept-only-essential"],
        "accept": ["a._brlbs-btn-accept-all", ".brlbs-btn-accept-all"],
    },
    {
        "name": "Complianz",
        "refuse": [".cmplz-btn.cmplz-deny"],
        "accept": [".cmplz-btn.cmplz-accept"],
    },
    {
        "name": "CookieYes",
        "refuse": [".cky-btn-reject"],
        "accept": [".cky-btn-accept"],
    },
    {
        "name": "Klaro",
        "refuse": [".klaro .cm-btn-decline", ".klaro .cn-decline"],
        "accept": [".klaro .cm-btn-success"],
    },
    {
        "name": "consentmanager",
        "refuse": ["#cmpwelcomebtnno a", "a.cmpboxbtnno", "#cmpbntnotxt"],
        "accept": ["#cmpwelcomebtnyes a", "a.cmpboxbtnyes"],
    },
    {
        "name": "Sourcepoint",
        "refuse": ["button.sp_choice_type_13", "button.sp_choice_type_REJECT_ALL"],
        "accept": ["button.sp_choice_type_11", "button.sp_choice_type_ACCEPT_ALL"],
    },
    {
        "name": "Quantcast",
        "refuse": ['.qc-cmp2-summary-buttons button[mode="secondary"]'],
        "accept": ['.qc-cmp2-summary-buttons button[mode="primary"]'],
    },
    {
        "name": "Cookie Notice",
        "refuse": ["#cn-refuse-cookie"],
        "accept": ["#cn-accept-cookie"],
    },
    {
        "name": "GDPR Cookie Consent",
        "refuse": ["#cookie_action_close_header_reject", "#wt-cli-reject-btn", ".cli_action_button.wt-cli-reject-btn"],
        "accept": ["#cookie_action_close_header", "#wt-cli-accept-all-btn"],
    },
    {
        "name": "tarteaucitron",
        "refuse": ["#tarteaucitronAllDenied2"],
        "accept": ["#tarteaucitronPersonalize2"],
    },
    {
        "name": "iubenda",
        "refuse": [".iubenda-cs-reject-btn"],
        "accept": [".iubenda-cs-accept-btn"],
    },
    {
        "name": "Osano",
        "refuse": [".osano-cm-denyAll", ".osano-cm-deny"],
        "accept": [".osano-cm-accept-all", ".osano-cm-accept"],
    },
    {
        "name": "TrustArc",
        "refuse": ["#truste-consent-required"],
        "accept": ["#truste-consent-button"],
    },
    {
        "name": "Google",
        "refuse": ["button#W0wltc", 'form[action*="consent.google"] button[aria-label*="ablehnen" i]'],
        "accept": ["button#L2AGLb"],
    },
]

# Matched against a button's text in lower case, without punctuation.
REFUSE_TEXTS = [
    r"^nur (technisch |unbedingt )?(notwendige|erforderliche|essenzielle|essentielle|funktionale)",
    r"^(technisch |unbedingt )?(notwendige|erforderliche|essenzielle|essentielle)( cookies)?( akzeptieren| zulassen| erlauben| verwenden| speichern)?$",
    r"^alle[s]? ablehnen",
    r"^(optionale |alle |alle optionalen )?(cookies )?ablehnen",
    r"^ablehnen",
    r"^nicht (akzeptieren|zustimmen|einverstanden)",
    r"ohne (einwilligung|zustimmung|akzeptieren|zustimmen)",
    r"^weiter ohne",
    r"^nein,? danke",
    r"^verweigern",
    r"^reject( all)?",
    r"^decline( all)?",
    r"^deny( all)?",
    r"^refuse( all)?",
    r"^(use |accept |allow |only |just )?(strictly )?(necessary|essential|required)( cookies)?( only)?$",
    r"(only|just) (strictly )?(necessary|essential|required)",
    r"^continue without (accepting|agreeing|consent)",
    r"^no,? thanks",
    r"^disagree",
    r"^i do not (accept|agree)",
    r"^do not (accept|consent|agree)",
]

ACCEPT_TEXTS = [
    r"^alle[s]? (cookies )?(akzeptieren|annehmen|zulassen|erlauben)",
    r"^(cookies )?(akzeptieren|annehmen|zulassen|erlauben)",
    r"^(ich )?stimme zu",
    r"^zustimmen",
    r"^einverstanden",
    r"^verstanden",
    r"^alles klar",
    r"^accept( all)?",
    r"^allow( all)?",
    r"^(i )?agree",
    r"^(yes,? )?i accept",
    r"^got it",
    r"^i understand",
    r"^ok(ay)?$",
]
