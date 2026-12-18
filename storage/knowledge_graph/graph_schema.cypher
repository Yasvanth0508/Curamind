// =============================================================================
// CuraMind Neo4j Knowledge Graph Schema Definition (Cypher)
// Aligned with Docs/DB-design.md (Static definition for Phase 3 alignment;
// executed during Phase 8 Knowledge Base Construction).
// =============================================================================

// --- Unique ID Constraints for Medical Entity Nodes ---
CREATE CONSTRAINT disease_id_unique IF NOT EXISTS
FOR (n:Disease) REQUIRE n.disease_id IS UNIQUE;

CREATE CONSTRAINT symptom_id_unique IF NOT EXISTS
FOR (n:Symptom) REQUIRE n.symptom_id IS UNIQUE;

CREATE CONSTRAINT medication_id_unique IF NOT EXISTS
FOR (n:Medication) REQUIRE n.medication_id IS UNIQUE;

CREATE CONSTRAINT treatment_id_unique IF NOT EXISTS
FOR (n:Treatment) REQUIRE n.treatment_id IS UNIQUE;

CREATE CONSTRAINT risk_id_unique IF NOT EXISTS
FOR (n:RiskFactor) REQUIRE n.risk_id IS UNIQUE;

CREATE CONSTRAINT test_id_unique IF NOT EXISTS
FOR (n:DiagnosticTest) REQUIRE n.test_id IS UNIQUE;

CREATE CONSTRAINT outcome_id_unique IF NOT EXISTS
FOR (n:ClinicalOutcome) REQUIRE n.outcome_id IS UNIQUE;

// --- Traceability Constraint for EvidenceChunk References ---
CREATE CONSTRAINT evidence_chunk_id_unique IF NOT EXISTS
FOR (n:EvidenceChunk) REQUIRE n.chunk_id IS UNIQUE;

// --- Search Indexes on Entity Names and Evidence Identifiers ---
CREATE INDEX disease_name_idx IF NOT EXISTS FOR (n:Disease) ON (n.name);
CREATE INDEX symptom_name_idx IF NOT EXISTS FOR (n:Symptom) ON (n.name);
CREATE INDEX medication_name_idx IF NOT EXISTS FOR (n:Medication) ON (n.name);
CREATE INDEX treatment_name_idx IF NOT EXISTS FOR (n:Treatment) ON (n.name);
CREATE INDEX risk_name_idx IF NOT EXISTS FOR (n:RiskFactor) ON (n.name);
CREATE INDEX test_name_idx IF NOT EXISTS FOR (n:DiagnosticTest) ON (n.name);
CREATE INDEX outcome_name_idx IF NOT EXISTS FOR (n:ClinicalOutcome) ON (n.name);
CREATE INDEX evidence_chunk_doc_idx IF NOT EXISTS FOR (n:EvidenceChunk) ON (n.document_id);

// --- Relationship Types (Reference) ---
// (:Disease)-[:HAS_SYMPTOM]->(:Symptom)
// (:Disease)-[:TREATED_BY]->(:Medication)
// (:Disease)-[:HAS_TREATMENT]->(:Treatment)
// (:Disease)-[:ASSOCIATED_WITH]->(:RiskFactor)
// (:Disease)-[:DIAGNOSED_BY]->(:DiagnosticTest)
// (:Treatment)-[:HAS_OUTCOME]->(:ClinicalOutcome)
// (:Medication)-[:INTERACTS_WITH]->(:Medication)
// (:Disease|Symptom|Medication|Treatment|RiskFactor|DiagnosticTest|ClinicalOutcome)-[:SUPPORTED_BY]->(:EvidenceChunk)
