CREATE TABLE organizations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    demo boolean NOT NULL DEFAULT false,
    name text NOT NULL, category text, city text, address text,
    latitude numeric, longitude numeric, phone text, email text, website text,
    telegram text, opening_date date, inn text, legal_name text,
    status text NOT NULL DEFAULT 'NEW' CHECK (status IN
        ('NEW','RESEARCHING','INCOMPLETE','CONFLICT','VERIFIED','PROBABLE','REJECTED')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    last_verified_at timestamptz,
    payload jsonb
);

CREATE FUNCTION protect_organization_id() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.id IS DISTINCT FROM NEW.id THEN
        RAISE EXCEPTION 'organization id is immutable';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER immutable_organization_id BEFORE UPDATE OF id ON organizations
FOR EACH ROW EXECUTE FUNCTION protect_organization_id();

CREATE TABLE incoming_candidates (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id uuid NOT NULL, demo boolean NOT NULL,
    organization_id uuid REFERENCES organizations,
    source_type text NOT NULL, source_url text, external_id text,
    name text, address text, phone text, city text, raw_data jsonb NOT NULL,
    processing_status text NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX candidates_batch ON incoming_candidates(batch_id);

CREATE TABLE organization_sources (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations,
    source_type text NOT NULL, source_name text NOT NULL, source_url text, external_id text,
    name text, category text, city text, address text, phone text, email text,
    website text, telegram text, opening_date date, raw_text text, raw_data jsonb,
    published_at timestamptz, collected_at timestamptz NOT NULL DEFAULT now(),
    CHECK (source_url IS NOT NULL OR external_id IS NOT NULL)
);
CREATE INDEX sources_organization ON organization_sources(organization_id);

CREATE TABLE contacts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations,
    full_name text NOT NULL, position text NOT NULL, phone text, email text, telegram text,
    business_contact text, source_id uuid REFERENCES organization_sources,
    is_verified boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE verification_results (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organizations,
    field_name text NOT NULL, selected_value jsonb, status text NOT NULL,
    explanation text NOT NULL, source_ids uuid[] NOT NULL,
    verified_at timestamptz NOT NULL DEFAULT now()
);
