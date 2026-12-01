# The group listed for each cancer type under "People who can help" (docs/find.html, HELP_BY_TYPE)

The list was approved by Neha Agrawal on 1 December 2026. The rule on the page: groups are listed because they help people find and
understand trials at no cost; these are not endorsements, and no group pays to appear.

Each row below is what the group's own page said when it was opened on 1 December 2026. No phone number was called, and no group was
asked whether it wants to be listed. Re-open each page before changing a row, and at least once a year: `tests/finder_check.py` checks
the form of each entry (key, sentence, https link, phone format). `tests/help_links_check.py` tries every link in each refresh and warns on
the run page when one stops opening (latest result: `out/help_links.json`); it cannot tell whether a page still says what the row says.

On 1 December 2026 the check could settle 15 of the 21 links from GitHub's servers. Six cannot be checked automatically and need a
person to click them now and then: Komen, Debbie's Dream Foundation, Kidney Cancer Association, Cholangiocarcinoma Foundation and
Blood Cancer United show a "checking your browser" wall to automated visitors, and the MDS Foundation answers "not found" to them
although its page opens for a person. The Debbie's Dream Foundation address has therefore never been confirmed by any means.

| Cancer type (key) | Group | Page linked | Phone on that page | Notes |
|---|---|---|---|---|
| bladder_urothelial | Bladder Cancer Advocacy Network | https://bcan.org/clinicaltrials/ | 833-275-4222 (Support Line; hours not given) | Link and number are as BCAN's resources page (https://bcan.org/bcan-resources-to-help-your-patients/) gives them; the dashboard page itself was not opened |
| brain_cns | National Brain Tumor Society | https://braintumor.org/brain-tumors/diagnosis-treatment/stages-of-treatment/clinical-trial-finder/ | none for trial help | "Contact NBTS" on a trial reaches its Patient Support & Navigation team |
| breast | Susan G. Komen | https://komen.org/clinical-trials/ | 1-877-465-6636 | Patient Care Center navigators; hours not on that page |
| colorectal | Fight Colorectal Cancer | https://fightcolorectalcancer.org/patient-caregivers/education-resources/clinical-trials/ | none | Neha's choice over the Colorectal Cancer Alliance. Its Clinical Trial Finder page said "under construction" on 1 Dec 2026, so the explainer page is linked: change the link and the sentence when the finder returns |
| gastric_esophageal | Debbie's Dream Foundation: Curing Stomach Cancer | https://debbiesdream.org/patient-resource-education-program | 877-646-5864 (Stomach Cancer Helpline, run with CancerCare) | **From search results, at Neha's instruction; the group's own page was not opened.** The mentor program (PREP) is as two 211 directories and a 2021 release describe it; the helpline is as cancercare.org's stomach cancer page gives it. Stomach cancer only: nothing listed for esophageal cancer |
| gynecologic | Ovarian Cancer Research Alliance | https://ocrahope.org/resources-support/clinical-trial-navigator/ | none on the page | Ovarian only; nothing listed for uterine or cervical cancer |
| head_neck | Head and Neck Cancer Alliance | https://www.headandneck.org/hnc-resources/clinical-trials/clinical-trial-finder/ | (866) 914-6994 (trial navigators, through Carebox) | The page also shows sponsors' featured trials |
| kidney | Kidney Cancer Association | https://www.kidneycancer.org/clinical-trials-finder/ | 1-800-850-9132 | A different number, 1-800-544-3522, appears in search results for its Patient Navigator Program; the number on the page is the one used |
| leukemia | Blood Cancer United (in the code, not in HELP_BY_TYPE) | | 1-800-955-4572 | Not re-opened on 1 Dec 2026 |
| liver_biliary | Cholangiocarcinoma Foundation | https://www.cholangiocarcinoma.org/connect-with-a-patient-advocate/ | none (calls are booked online) | Bile duct cancer only. The advocate page does not mention trials; the foundation has a separate clinical trials page, not opened. No liver cancer (HCC) group |
| lung | LUNGevity | https://www.lungevity.org/patients-care-partners/navigating-your-diagnosis | 833-797-5800 (HELPLine, Mon–Fri 9–5 ET) | Its "find a clinical trial" address now lands on this page. A 2023 LUNGevity page gives a trial-navigator line, 877-769-4834, and a finder at clinicaltrials.lungevity.org: neither confirmed current |
| lymphoma | Lymphoma Research Foundation | https://lymphoma.org/resourcecenter/treatmentnavigation/ | 800-500-9976 | |
| mds_mpn | MDS Foundation | https://mds-foundation.org/learn/clinical-trials/find-a-trial | 1-800-637-0839 (patient liaison) | MDS only; Blood Cancer United, shown second, serves MPN |
| melanoma_skin | Melanoma Research Alliance | https://www.curemelanoma.org/patient-eng/clinical-trial-locator/clinical-trial-faq | none for trial help | The matching tool is run by Antidote |
| myeloma | Multiple Myeloma Research Foundation | https://themmrf.org/support/patient-navigation-center/ | 1-888-841-6673 (Mon–Fri 9–7 ET) | Nurse navigators |
| neuroendocrine_endocrine | Neuroendocrine Tumor Research Foundation | https://netrf.org/for-patients/nets-info/net-treatments/clinical-trials | none for trial help | Explains trials; its only trial search link is ClinicalTrials.gov. The page's own canonical address contains "old-for-patients", so it may be moved. Nothing listed for thyroid cancer |
| pancreatic | Pancreatic Cancer Action Network | https://pancan.org/facing-pancreatic-cancer/patient-services/ | (877) 272-6226 | Hours not on the page |
| prostate | ZERO Prostate Cancer | https://zerocancer.org/help-and-support/find-clinical-trial | none for trial help | The page featured two sponsors' trials and says ZERO endorses no specific trial |
| sarcoma | Sarcoma Foundation of America | https://www.curesarcoma.org/ | none used | **From search results, at Neha's instruction; the group's own page was not opened.** AACR's listing says the site has patient information about sarcoma, treatment and clinical trials. A trial-navigating line, 800-536-8718, appears only in an old forum post and is not used. The home page is linked because no trials page address was confirmed |
| other_named, multi, other_unclassified | none | | | The national helplines only |
