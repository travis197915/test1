"""Short forms the articles cannot settle on their own.

The abbreviation table is read from "long form (SF)" in 28 million abstracts. That fails for a
short form with a digit in it (T2D), and for one whose commonest meaning in all of medicine is
not its meaning in a medical-information question (MACE, CV). This list is checked first.
A short form with two meanings here is settled by the drug in the question, or left as typed.
Matching is exact, including case. Add to it freely: it is the one hand-kept list in the project.
"""

KNOWN: dict[str, list[str]] = {
    # metabolic and cardiovascular
    "T2D": ["type 2 diabetes"], "T2DM": ["type 2 diabetes mellitus"],
    "T1D": ["type 1 diabetes"], "T1DM": ["type 1 diabetes mellitus"],
    "HbA1c": ["glycated hemoglobin"], "HBA1C": ["glycated hemoglobin"],
    "MACE": ["major adverse cardiovascular events"], "CV": ["cardiovascular"], "CVD": ["cardiovascular disease"],
    "CVOT": ["cardiovascular outcomes trial"], "CKD": ["chronic kidney disease"],
    "HFpEF": ["heart failure with preserved ejection fraction"],
    "MASH": ["metabolic dysfunction-associated steatohepatitis"], "NASH": ["nonalcoholic steatohepatitis"],
    "MASLD": ["metabolic dysfunction-associated steatotic liver disease"], "NAFLD": ["nonalcoholic fatty liver disease"],
    "OSA": ["obstructive sleep apnea"], "PCOS": ["polycystic ovary syndrome"],
    "GLP1": ["glucagon-like peptide 1"], "GIP": ["glucose-dependent insulinotropic polypeptide"],
    # immunology and dermatology
    "RA": ["rheumatoid arthritis"], "PsA": ["psoriatic arthritis"], "PsO": ["psoriasis"], "AS": ["ankylosing spondylitis"],
    "axSpA": ["axial spondyloarthritis"], "AA": ["alopecia areata"], "SLE": ["systemic lupus erythematosus"],
    "JIA": ["juvenile idiopathic arthritis"], "UC": ["ulcerative colitis"], "CD": ["Crohn disease"],
    "IBD": ["inflammatory bowel disease"], "HS": ["hidradenitis suppurativa"],
    "AD": ["Alzheimer disease", "atopic dermatitis"],
    # oncology
    "EBC": ["early breast cancer"], "MBC": ["metastatic breast cancer"], "ABC": ["advanced breast cancer"],
    "NSCLC": ["non-small cell lung cancer"], "MTC": ["medullary thyroid cancer"],
    "CLL": ["chronic lymphocytic leukemia"], "MCL": ["mantle cell lymphoma"],
    # neuroscience and other
    "ARIA": ["amyloid-related imaging abnormalities"], "MCI": ["mild cognitive impairment"],
    "CGRP": ["calcitonin gene-related peptide"], "MOH": ["medication overuse headache"],
    "ADHD": ["attention deficit hyperactivity disorder"], "ED": ["erectile dysfunction"],
    "BPH": ["benign prostatic hyperplasia"], "PAH": ["pulmonary arterial hypertension"],
    "GHD": ["growth hormone deficiency"],
    # laboratory values and trial endpoints
    "AST": ["aspartate aminotransferase"], "ALT": ["alanine aminotransferase"], "eGFR": ["estimated glomerular filtration rate"],
    "ORR": ["objective response rate"], "IDFS": ["invasive disease-free survival"], "DRFS": ["distant relapse-free survival"],
    "pCR": ["pathological complete response"],
}
