CREATE CONSTRAINT concept_id IF NOT EXISTS FOR (c:Concept) REQUIRE c.id IS UNIQUE;
CREATE CONSTRAINT name_norm IF NOT EXISTS FOR (n:Name) REQUIRE n.norm IS UNIQUE;
CREATE CONSTRAINT brand_key IF NOT EXISTS FOR (b:Brand) REQUIRE b.key IS UNIQUE;
CREATE CONSTRAINT abbreviation_short IF NOT EXISTS FOR (a:Abbreviation) REQUIRE a.short IS UNIQUE;
CREATE CONSTRAINT trial_name IF NOT EXISTS FOR (t:Trial) REQUIRE t.name IS UNIQUE;
CREATE INDEX concept_name IF NOT EXISTS FOR (c:Concept) ON (c.name);
CREATE INDEX concept_kind IF NOT EXISTS FOR (c:Concept) ON (c.kind);
CREATE INDEX brand_name IF NOT EXISTS FOR (b:Brand) ON (b.name);
CREATE FULLTEXT INDEX concept_text IF NOT EXISTS FOR (c:Concept) ON EACH [c.name, c.also_called, c.definition];
