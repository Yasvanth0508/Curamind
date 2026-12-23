# CuraMind · Part 1 document collection strategy

**Module 1 · 2026-12-20 UTC · Non-commercial academic use only.** This is a source-selection proposal, not permission to fetch the corpus. The [manifest](../data/corpus/metadata/document_manifest.json) holds 30 shortlisted records. The [reference list](Part1-Selected-Documents.md) gives the per-record rationale and status. See the [verification report](../results/part1/reports/module_1_collection_verification_report.md) for exclusions and remaining checks.

| Category | Target | Approved | Licence Review Required | Rejected |
|---|---:|---:|---:|---:|
| Guidelines and consensus | 2 | 2 | 0 | 0 |
| Systematic reviews | 6 | 6 | 0 | 1 |
| RCT publications | 10 | 10 | 0 | 2 |
| Observational research | 6 | 6 | 0 | 0 |
| ClinicalTrials.gov records | 6 | 0 | 6 | 0 |
| **Total** | **30** | **24** | **6** | **3** |

Rejected records are additional screened alternatives, not part of the 30 slots. Target 24 papers and six structured records, not 30 independent studies. No score was inferred from category.

## Selection and sources

1. Look up the two nominated works by DOI in [PubMed](https://pubmed.ncbi.nlm.nih.gov/). Keep the [Brazilian guideline](https://journals.cardiol.br/article/diretriz-de-sindrome-coronariana-cronica-2025/) and [Korean expert consensus](https://pc.e-kcj.org/DOIx.php?id=10.4070/kcj.2026.0191) distinct. Original publisher links identify the requested sources, not retrieval endpoints. Use their exact DOI-matched PMC deposits for licensing and future automation because they provide machine-readable rights without scraping the publishers. The Portuguese guideline has no indexed abstract; the title, society and deposited bibliographic identity establish scope. Preserve the original language and validate any translation separately.
2. Use PubMed E-utilities for discovery and bibliographic screening, not as licensed article text. Screen coronary populations, interventions, methods, endpoints, available results, year, author and publication type. Require an actual trial comparison and results for RCTs, an identifiable design for cohorts and case-control papers, and synthesis methods for reviews. Exclude retractions, protocols, unrelated endpoints, editorials, uncertain identifiers and duplicates. An index tag alone is insufficient.
3. Verify each publication via the [PMC OA Subset](https://pmc.ncbi.nlm.nih.gov/tools/openftlist/), [PMC Cloud](https://pmc.ncbi.nlm.nih.gov/tools/pmcaws/) version metadata, [PMC OAI-PMH](https://pmc.ncbi.nlm.nih.gov/tools/oai/) front matter only (`pmc_fm`) and HTTP HEAD on the XML object. Require OA status, negative retraction flag, concordant DOI/PMID/PMCID, an explicit permitted licence and a reachable XML endpoint. No full document GET, publisher scraping or abstract redistribution. This verifies availability, not completeness or extraction quality.
4. Use [ClinicalTrials.gov API v2](https://clinicaltrials.gov/data-api/about-api) for structured facts only. Require an official title, matching NCT number, coronary population, completed status, a posted results date, `hasResults=true` and relevant outcome definitions. Do not import linked articles, attachments, proprietary instruments, personal contacts or outcome data tables. Trial sponsors are not listed as publication authors.

## Reproducible discovery log

PubMed DOI lookup: `10.36660/abc.20250619[doi] OR 10.4070/kcj.2026.0191[doi]`. Production searches below used ESearch followed by EFetch bibliographic metadata, up to 40 hits per query in default order. An initial `pmc[sb]` pilot returned no results; it was replaced by the working `"pubmed pmc"[sb]` filter. PMC presence is not OA clearance.

1. `(coronary[ti] OR angina[ti] OR myocardial infarction[ti]) AND "pubmed pmc"[sb] AND 2017:2026[dp] NOT (retracted publication[pt] OR protocol[ti]) AND (systematic review[pt] OR meta-analysis[pt]) AND (smoking OR obesity OR diabetes) AND (meta-analysis[ti] OR systematic review[ti])`
2. `(coronary[ti] OR angina[ti] OR myocardial infarction[ti]) AND "pubmed pmc"[sb] AND 2017:2026[dp] NOT (retracted publication[pt] OR protocol[ti]) AND (systematic review[pt] OR meta-analysis[pt]) AND (antiplatelet) AND (meta-analysis[ti] OR systematic review[ti])`
3. `(coronary[ti] OR angina[ti] OR myocardial infarction[ti]) AND "pubmed pmc"[sb] AND 2017:2026[dp] NOT (retracted publication[pt] OR protocol[ti]) AND (systematic review[pt] OR meta-analysis[pt]) AND (statin OR lipid-lowering) AND (meta-analysis[ti] OR systematic review[ti])`
4. `(coronary[ti] OR angina[ti] OR myocardial infarction[ti]) AND "pubmed pmc"[sb] AND 2017:2026[dp] NOT (retracted publication[pt] OR protocol[ti]) AND (systematic review[pt] OR meta-analysis[pt]) AND (revascularization) AND (meta-analysis[ti] OR systematic review[ti])`
5. `(coronary[ti] OR angina[ti] OR myocardial infarction[ti]) AND "pubmed pmc"[sb] AND 2017:2026[dp] NOT (retracted publication[pt] OR protocol[ti]) AND (systematic review[pt] OR meta-analysis[pt]) AND (diagnostic accuracy) AND (meta-analysis[ti] OR systematic review[ti])`
6. `(coronary[ti] OR angina[ti] OR myocardial infarction[ti]) AND "pubmed pmc"[sb] AND 2017:2026[dp] NOT (retracted publication[pt] OR protocol[ti]) AND (systematic review[pt] OR meta-analysis[pt]) AND (cardiovascular outcomes) AND (meta-analysis[ti] OR systematic review[ti])`
7. `(coronary[ti] OR angina[ti] OR myocardial infarction[ti]) AND "pubmed pmc"[sb] AND 2017:2026[dp] NOT (retracted publication[pt] OR protocol[ti]) AND randomized controlled trial[pt] AND (antiplatelet[ti] OR ticagrelor[ti] OR clopidogrel[ti]) NOT (post hoc[ti] OR subgroup[ti] OR secondary analysis[ti])`
8. `(coronary[ti] OR angina[ti] OR myocardial infarction[ti]) AND "pubmed pmc"[sb] AND 2017:2026[dp] NOT (retracted publication[pt] OR protocol[ti]) AND randomized controlled trial[pt] AND (statin[ti] OR evolocumab[ti] OR alirocumab[ti] OR atorvastatin[ti] OR ezetimibe[ti]) NOT (post hoc[ti] OR subgroup[ti] OR secondary analysis[ti])`
9. `(coronary[ti] OR angina[ti] OR myocardial infarction[ti]) AND "pubmed pmc"[sb] AND 2017:2026[dp] NOT (retracted publication[pt] OR protocol[ti]) AND randomized controlled trial[pt] AND (stent[ti] OR revascularization[ti] OR angioplasty[ti]) NOT (post hoc[ti] OR subgroup[ti] OR secondary analysis[ti])`
10. `(coronary[ti] OR angina[ti] OR myocardial infarction[ti]) AND "pubmed pmc"[sb] AND 2017:2026[dp] NOT (retracted publication[pt] OR protocol[ti]) AND randomized controlled trial[pt] AND (ranolazine OR ivabradine OR trimetazidine OR antianginal OR nicorandil OR diltiazem OR amlodipine) NOT (post hoc[ti] OR subgroup[ti] OR secondary analysis[ti])`
11. `(coronary[ti] OR angina[ti] OR myocardial infarction[ti]) AND "pubmed pmc"[sb] AND 2017:2026[dp] NOT (retracted publication[pt] OR protocol[ti]) AND randomized controlled trial[pt] AND (rehabilitation[ti] OR lifestyle[ti] OR exercise[ti] OR secondary prevention[ti]) NOT (post hoc[ti] OR subgroup[ti] OR secondary analysis[ti])`
12. `(coronary[ti] OR angina[ti] OR myocardial infarction[ti]) AND "pubmed pmc"[sb] AND 2017:2026[dp] NOT (retracted publication[pt] OR protocol[ti]) AND "prospective cohort"[ti] AND (diabetes OR smoking OR hypertension OR obesity) NOT review[pt]`
13. `(coronary[ti] OR angina[ti] OR myocardial infarction[ti]) AND "pubmed pmc"[sb] AND 2017:2026[dp] NOT (retracted publication[pt] OR protocol[ti]) AND "retrospective cohort"[ti] AND (diabetes OR smoking OR hypertension OR obesity) NOT review[pt]`
14. `(coronary[ti] OR angina[ti] OR myocardial infarction[ti]) AND "pubmed pmc"[sb] AND 2017:2026[dp] NOT (retracted publication[pt] OR protocol[ti]) AND "case-control"[ti] AND (diabetes OR smoking OR hypertension OR obesity) NOT review[pt]`

Queries 1–6 target prevention, antiplatelets, lipid lowering, revascularization, diagnosis and outcomes. Queries 7–11 target two RCT publications each. Queries 12–14 target two prospective, two retrospective and two case-control studies. These bounded searches favor recent indexed work and are not a systematic census or a clinical recommendation.

Registry API queries used `filter.overallStatus=COMPLETED`, `filter.advanced=AREA[HasResults]true`, `pageSize=10` and `query.term` values `NCT01225562`, `NCT01663402`, `NCT01471522`, `NCT01442038`, `NCT01327846`, `AREA[Condition]CORONARY AND AREA[InterventionName]exercise`. Five landmark NCT lookups plus one topical search. Fields requested: `NCTId,OfficialTitle,BriefTitle,Acronym,OverallStatus,StartDate,CompletionDate,PrimaryCompletionDate,StudyFirstPostDate,ResultsFirstPostDate,LastUpdatePostDate,LeadSponsorName,Condition,InterventionName,InterventionType,PrimaryOutcomeMeasure,PrimaryOutcomeTimeFrame,SecondaryOutcomeMeasure,SecondaryOutcomeTimeFrame,HasResults,EnrollmentCount,DesignAllocation,DesignMasking,Phase,ReferencePMID`. References were used to test overlap only. Date source: [API version](https://clinicaltrials.gov/api/v2/version), version 2.0.5, dataTimestamp `2026-12-18T10:00:05`. Registry first-posted years predate the publication search window; the studies were retained for posted result definitions and the specific design contributions described in each record, not as recent articles.

## Rights and attribution

The U.S. National Library of Medicine is the source of PubMed, PMC and ClinicalTrials.gov data. NIH NLM NCBI PubMed Central (PMC) Article Datasets – Full-Text Biomedical and Life Sciences Journal Articles on AWS was accessed for metadata on 2026-12-20 via [PMC Cloud](https://registry.opendata.aws/ncbi-pmc). See [dataset terms](https://pmc-oa-opendata.s3.amazonaws.com/README.txt). Neither NLM nor study sponsors endorse CuraMind. Retain attribution and notices, make changes explicit, and keep data current or label dated snapshots as required.

- [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) and [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/) permit copying and adaptation under their conditions. Internal noncommercial storage, extraction and embedding of the licensed article text are within this project's screening scope. This is not a separate explicit AI licence. Keep creator credits, title, DOI, source, rights notices, licence URL and change history. No commercial use of NC items. Exclude separately credited material and check corrections before processing. No publisher automation rights inferred. Recheck at acquisition.
- Source: **ClinicalTrials.gov, U.S. National Library of Medicine**. Registry data processed `2026-12-18T10:00:05`; selected and transformed by CuraMind on 2026-12-20. Review [terms](https://clinicaltrials.gov/about-site/terms-conditions), [linking guidance](https://clinicaltrials.gov/about-site/linking-to) and [NLM API guidance](https://www.nlm.nih.gov/pubs/techbull/ja25/ja25_clinical_trials_screen-scraping.html). Use current linked records, disclose processing dates and transformations, avoid proprietary claims, endorsement and marketing. API access is established; the complete current terms and third-party rights were not independently confirmed for all retained text. No approval for registry ingestion, embedding or republication. Resolve by checking operative terms and clearing or omitting protected wording.

## Handoff and deduplication

IDs start at `CAD_DOC_101` to avoid sample/test IDs. Keep these assignments stable. Project only the eight `DocumentMetadata` fields supported by the existing contract; `created_at` is omitted and defaults to null. Other fields belong to the collection manifest. `Clinical Guideline` is the only compatible umbrella enum for the Korean record; `study_design=Expert consensus` and `formal_guideline=false` are authoritative. Do not infer a guideline grade. Observational records use `Original Research`. Publication year is the journal issue year or, for registry records, first posting year. Metadata retrieval dates are not corpus acquisition dates.

Compare DOI and PMID, NCT and alternate registration IDs, Unicode-normalized titles, first author/year and linked publication PMIDs. Investigate collisions by study design, setting and intervention. Group linked records at study level even when retained separately. No attempt is made to sum primary evidence across reviews. Missing registration links or review overlap cannot be ruled out by bibliographic screening. Every `download_authorized` flag remains false pending user approval. Do not use a direct Pydantic import to bypass rights checks; the model ignores manifest-only fields.

## Revision · Alternative records

Preserve the first 24 paper IDs. CAD_DOC_125 through CAD_DOC_130 are retired; the six replacement registry records use CAD_DOC_131 through CAD_DOC_136. Keep current category quotas and selection gates. The query log above describes the initial shortlist. For the replacement search, the same API field projection and filters were used with page size 15 and these terms:

- `NCT02270242`
- `NCT00202878`
- `NCT02184195`
- `NCT00064727`
- `NCT02551094`
- `AREA[Condition]"Coronary Artery Disease" AND AREA[InterventionName]exercise`
- `NCT01740479`
- `AREA[Condition]Angina AND AREA[InterventionName]Ranolazine`
- `AREA[Condition]"Coronary Artery Disease" AND AREA[InterventionName]rehabilitation`
- `AREA[Condition]"Coronary Artery Disease" AND AREA[InterventionName]stent`

Require both the individual study's `hasResults` and results-first-posted date: NCT01740479 lacked these and was not retained. NCT02184195 and NCT00064727 were not appropriate for their target CAD topics. Discard unrelated hits. Use direct study links and source timestamps. The separate paper options derive from the existing PubMed searches and are listed in the reference document, not included in the manifest or approval totals.
