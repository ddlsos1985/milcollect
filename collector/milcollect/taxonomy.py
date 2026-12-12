"""分门别类：军种识别与情报价值标签。规则先行，后续可替换为模型。"""
from __future__ import annotations

import re

SERVICE_PATTERNS = {
    "army": [r"\bU\.?S\.?\s+Army\b", r"\bArmy\b", r"\bUSACE\b", r"\bSoldiers?\b",
             r"\bAir\s+Defense\s+Artillery\b", r"\bAAMDC\b", r"\bADA\s+(?:Brigade|Battalion|School)\b"],
    "navy": [r"\bU\.?S\.?\s+Navy\b", r"\bNavy\b", r"\bSailors?\b", r"\bUSS\s+\w+",
             r"\bFleet\b", r"\bCarrier\s+Strike\s+Group\b", r"\bAmphibious\s+Ready\s+Group\b"],
    "airforce": [r"\bAir\s+Force\b", r"\bAirm[ae]n\b", r"\bUSAF\b", r"\bPACAF\b", r"\bUSAFE\b",
                 r"\bAir\s+Combat\s+Command\b", r"\bGlobal\s+Strike\s+Command\b"],
    "marines": [r"\bMarine\s+Corps\b", r"\bMarines?\b", r"\bUSMC\b"],
    "spaceforce": [r"\bSpace\s+Force\b", r"\bGuardians?\b"],
    "coastguard": [r"\bCoast\s+Guard\b", r"\bCoast\s+Guardsm[ae]n\b"],
}

# 防空反导单独成标，是本项目的重点关注方向
TAG_PATTERNS = {
    "防空反导": [r"\bair\s+defen[cs]e\b", r"\bair\s+and\s+missile\s+defen[cs]e\b", r"\bAMD\b",
                  r"\bAAMDC\b", r"\bADA\b", r"\bPatriot\b", r"\bPAC-?3\b", r"\bTHAAD\b",
                  r"\bSHORAD\b", r"\bM-?SHORAD\b", r"\bIFPC\b", r"\bC-?RAM\b", r"\bAvenger\b",
                  r"\bStinger\b", r"\bIron\s+Dome\b", r"\bcounter-?UAS\b", r"\bC-?UAS\b",
                  r"\bcounter-?drone\b", r"\bintegrated\s+air\s+and\s+missile\s+defen[cs]e\b",
                  r"\bIAMD\b", r"\bmissile\s+defen[cs]e\b", r"\binterceptor\b"],
    "部署调动": [r"\bdeploy(?:ed|ment|ing|s)?\b", r"\brotation\b", r"\brotat(?:e|ed|ing)\b",
                 r"\bforward[- ]deployed\b", r"\bmobiliz(?:e|ed|ation)\b", r"\bTDY\b", r"\bsurge\b"],
    "训练演训": [r"\bexercise[s]?\b", r"\btraining\b", r"\bdrill[s]?\b", r"\bwargame[s]?\b",
                 r"\blive[- ]fire\b", r"\bmaneuver[s]?\b", r"\breadiness\b"],
    "装备武器": [r"\bF-35\b", r"\bF-22\b", r"\bF-15\b", r"\bF-16\b", r"\bB-21\b", r"\bB-52\b",
                 r"\bM1\s+Abrams\b", r"\bHIMARS\b", r"\bPatriot\b", r"\bTHAAD\b", r"\bStryker\b",
                 r"\bcarrier\b", r"\bdestroyer\b", r"\bsubmarine\b", r"\bdrones?\b", r"\bUAS\b",
                 r"\bhelicopter[s]?\b", r"\bBlack\s+Hawk\b"],
    "人事政策": [r"\bpromotion[s]?\b", r"\bretirement\b", r"\baward[s]?\b", r"\bchange\s+of\s+command\b",
                 r"\breenlist\b", r"\bpolicy\b", r"\bdirective\b", r"\bpay\b", r"\bhousing\b"],
    "招募宣传": [r"\brecruit(?:s|ing|ment)?\b", r"\benlist(?:s|ed|ment)?\b", r"\bboot\s+camp\b",
                 r"\bjoin(?:ing)?\s+the\b", r"\bcareer[s]?\b"],
    "事故灾害": [r"\bcrash(?:ed|es)?\b", r"\bmishap[s]?\b", r"\baccident[s]?\b", r"\bfire\b",
                 r"\bexplosion\b", r"\binvestigation\b", r"\bcasualt(?:y|ies)\b", r"\bkilled\b"],
    "作战行动": [r"\bstrike[s]?\b", r"\bcombat\b", r"\boperation[s]?\b", r"\bkinetic\b",
                 r"\bairstrike[s]?\b", r"\bintercept[s]?\b", r"\bengagement\b"],
    "战略政策": [r"\bstrategy\b", r"\bbudget\b", r"\bacquisition\b", r"\bpentagon\b",
                 r"\bsecretary\b", r"\bgeneral\s+officer\b"],
    "基地设施": [r"\bbase\b", r"\binstallation\b", r"\bgarrison\b", r"\bair\s+base\b",
                 r"\bnaval\s+station\b", r"\bcamp\s+\w+"],
}

SERVICE_ZH = {
    "army": "陆军",
    "navy": "海军",
    "airforce": "空军",
    "marines": "海军陆战队",
    "spaceforce": "太空军",
    "coastguard": "海岸警卫队",
    "joint": "联合/国防部",
}

TAG_ORDER = list(TAG_PATTERNS.keys())


def detect_services(text: str) -> list[str]:
    t = text or ""
    found = []
    for service, patterns in SERVICE_PATTERNS.items():
        if any(re.search(p, t, re.I) for p in patterns):
            found.append(service)
    return found


def detect_tags(text: str, defaults: list[str] | None = None) -> list[str]:
    t = text or ""
    found = [tag for tag, patterns in TAG_PATTERNS.items() if any(re.search(p, t, re.I) for p in patterns)]
    for d in defaults or []:
        if d and d not in found:
            found.append(d)
    return [t for t in TAG_ORDER if t in found] + [t for t in found if t not in TAG_ORDER]


def services_label(codes: list[str] | str | None) -> str:
    if not codes:
        return "未分类"
    if isinstance(codes, str):
        codes = [c for c in codes.split(",") if c]
    return " / ".join(SERVICE_ZH.get(c, c) for c in codes)
