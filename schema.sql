---
-- PostgreSQL database dump
--

\restrict sqihz0uOMQYdbgFanJjO6QtcuOjZFLe5FQehoWIyZdxKGwwxGB1TVPMCkZAZVZf

-- Dumped from database version 16.15
-- Dumped by pg_dump version 16.15

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: alembic_version; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.alembic_version (
    version_num character varying(32) NOT NULL
);


ALTER TABLE public.alembic_version OWNER TO postgres;

--
-- Name: api_keys; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.api_keys (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    prefix character varying(32) NOT NULL,
    key_hash character varying(64) NOT NULL,
    scopes json NOT NULL,
    expires_at timestamp with time zone,
    revoked_at timestamp with time zone,
    last_used_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.api_keys OWNER TO postgres;

--
-- Name: audit_logs; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.audit_logs (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    actor_type character varying(32) NOT NULL,
    actor_id uuid,
    action character varying(100) NOT NULL,
    resource_type character varying(100) NOT NULL,
    resource_id character varying(100),
    metadata json NOT NULL,
    request_id character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.audit_logs OWNER TO postgres;

--
-- Name: deliveries; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.deliveries (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    event_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    routing_rule_id uuid,
    delivery_mode character varying(16) DEFAULT 'live'::character varying NOT NULL,
    status character varying(32) DEFAULT 'pending'::character varying NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone,
    last_error text,
    delivered_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.deliveries OWNER TO postgres;

--
-- Name: destinations; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.destinations (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    url character varying(2048) NOT NULL,
    method character varying(10) DEFAULT 'POST'::character varying NOT NULL,
    timeout_seconds integer DEFAULT 10 NOT NULL,
    retry_policy character varying(32) DEFAULT 'exponential'::character varying NOT NULL,
    max_attempts integer DEFAULT 5 NOT NULL,
    rate_limit_per_minute integer,
    headers_encrypted text,
    version integer DEFAULT 1 NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.destinations OWNER TO postgres;

--
-- Name: events; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.events (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    source_id uuid NOT NULL,
    provider character varying(32) DEFAULT 'generic'::character varying NOT NULL,
    external_event_id character varying(255),
    event_type character varying(255) NOT NULL,
    occurred_at timestamp with time zone NOT NULL,
    idempotency_key character varying(255) NOT NULL,
    payload jsonb NOT NULL,
    raw_body bytea NOT NULL,
    status character varying(32) DEFAULT 'received'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.events OWNER TO postgres;

--
-- Name: organizations; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.organizations (
    id uuid NOT NULL,
    name character varying(255) NOT NULL,
    slug character varying(100) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.organizations OWNER TO postgres;

--
-- Name: outbox_events; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.outbox_events (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    aggregate_type character varying(64) NOT NULL,
    aggregate_id uuid NOT NULL,
    event_type character varying(128) NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    status character varying(32) DEFAULT 'pending'::character varying NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    dispatched_at timestamp with time zone,
    attempts integer DEFAULT 0 NOT NULL,
    last_error text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.outbox_events OWNER TO postgres;

--
-- Name: routing_rules; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.routing_rules (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    source_id uuid,
    destination_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    event_type_pattern character varying(255) DEFAULT '*'::character varying NOT NULL,
    conditions jsonb DEFAULT '[]'::jsonb NOT NULL,
    priority integer DEFAULT 0 NOT NULL,
    stop_on_match boolean DEFAULT false NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.routing_rules OWNER TO postgres;

--
-- Name: sources; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.sources (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    slug character varying(100) NOT NULL,
    description text,
    signing_secret_encrypted text NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    max_payload_bytes integer DEFAULT 1048576 NOT NULL
);


ALTER TABLE public.sources OWNER TO postgres;

--
-- Name: users; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.users (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    email character varying(320) NOT NULL,
    name character varying(255),
    role character varying(32) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    password_hash character varying(255),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.users OWNER TO postgres;

--
-- Name: alembic_version alembic_version_pkc; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.alembic_version
    ADD CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num);


--
-- Name: api_keys pk_api_keys; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT pk_api_keys PRIMARY KEY (id);


--
-- Name: audit_logs pk_audit_logs; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT pk_audit_logs PRIMARY KEY (id);


--
-- Name: deliveries pk_deliveries; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT pk_deliveries PRIMARY KEY (id);


--
-- Name: destinations pk_destinations; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.destinations
    ADD CONSTRAINT pk_destinations PRIMARY KEY (id);


--
-- Name: events pk_events; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT pk_events PRIMARY KEY (id);


--
-- Name: organizations pk_organizations; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT pk_organizations PRIMARY KEY (id);


--
-- Name: outbox_events pk_outbox_events; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.outbox_events
    ADD CONSTRAINT pk_outbox_events PRIMARY KEY (id);


--
-- Name: routing_rules pk_routing_rules; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT pk_routing_rules PRIMARY KEY (id);


--
-- Name: sources pk_sources; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT pk_sources PRIMARY KEY (id);


--
-- Name: users pk_users; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT pk_users PRIMARY KEY (id);


--
-- Name: api_keys uq_api_keys_prefix; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT uq_api_keys_prefix UNIQUE (prefix);


--
-- Name: events uq_events_org_id_source_id_idempotency_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT uq_events_org_id_source_id_idempotency_key UNIQUE (org_id, source_id, idempotency_key);


--
-- Name: organizations uq_organizations_slug; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT uq_organizations_slug UNIQUE (slug);


--
-- Name: outbox_events uq_outbox_events_aggregate_type_aggregate_id_event_type; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.outbox_events
    ADD CONSTRAINT uq_outbox_events_aggregate_type_aggregate_id_event_type UNIQUE (aggregate_type, aggregate_id, event_type);


--
-- Name: sources uq_sources_org_id_slug; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT uq_sources_org_id_slug UNIQUE (org_id, slug);


--
-- Name: users uq_users_org_id_email; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT uq_users_org_id_email UNIQUE (org_id, email);


--
-- Name: ix_api_keys_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_api_keys_org_id ON public.api_keys USING btree (org_id);


--
-- Name: ix_api_keys_user_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_api_keys_user_id ON public.api_keys USING btree (user_id);


--
-- Name: ix_audit_logs_org_id_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_audit_logs_org_id_created_at ON public.audit_logs USING btree (org_id, created_at);


--
-- Name: ix_deliveries_destination_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_destination_id ON public.deliveries USING btree (destination_id);


--
-- Name: ix_deliveries_event_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_event_id ON public.deliveries USING btree (event_id);


--
-- Name: ix_deliveries_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_org_id ON public.deliveries USING btree (org_id);


--
-- Name: ix_deliveries_org_id_status_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_org_id_status_created_at ON public.deliveries USING btree (org_id, status, created_at);


--
-- Name: ix_destinations_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_destinations_org_id ON public.destinations USING btree (org_id);


--
-- Name: ix_destinations_org_id_deleted_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_destinations_org_id_deleted_at ON public.destinations USING btree (org_id, deleted_at);


--
-- Name: ix_events_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_org_id ON public.events USING btree (org_id);


--
-- Name: ix_events_org_id_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_org_id_created_at ON public.events USING btree (org_id, created_at);


--
-- Name: ix_events_source_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_source_id ON public.events USING btree (source_id);


--
-- Name: ix_events_source_id_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_source_id_created_at ON public.events USING btree (source_id, created_at);


--
-- Name: ix_outbox_events_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_outbox_events_org_id ON public.outbox_events USING btree (org_id);


--
-- Name: ix_outbox_events_org_id_status; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_outbox_events_org_id_status ON public.outbox_events USING btree (org_id, status);


--
-- Name: ix_outbox_events_status_available_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_outbox_events_status_available_at ON public.outbox_events USING btree (status, available_at);


--
-- Name: ix_routing_rules_destination_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_destination_id ON public.routing_rules USING btree (destination_id);


--
-- Name: ix_routing_rules_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id ON public.routing_rules USING btree (org_id);


--
-- Name: ix_routing_rules_org_id_deleted_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id_deleted_at ON public.routing_rules USING btree (org_id, deleted_at);


--
-- Name: ix_routing_rules_org_id_enabled_priority; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id_enabled_priority ON public.routing_rules USING btree (org_id, enabled, priority);


--
-- Name: ix_routing_rules_org_id_source_id_enabled; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id_source_id_enabled ON public.routing_rules USING btree (org_id, source_id, enabled);


--
-- Name: ix_routing_rules_source_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_source_id ON public.routing_rules USING btree (source_id);


--
-- Name: ix_sources_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_sources_org_id ON public.sources USING btree (org_id);


--
-- Name: ix_sources_org_id_deleted_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_sources_org_id_deleted_at ON public.sources USING btree (org_id, deleted_at);


--
-- Name: ix_users_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_users_org_id ON public.users USING btree (org_id);


--
-- Name: uq_deliveries_event_id_destination_id_live; Type: INDEX; Schema: public; Owner: postgres
--

CREATE UNIQUE INDEX uq_deliveries_event_id_destination_id_live ON public.deliveries USING btree (event_id, destination_id) WHERE ((delivery_mode)::text = 'live'::text);


--
-- Name: api_keys fk_api_keys_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT fk_api_keys_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: api_keys fk_api_keys_user_id_users; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT fk_api_keys_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: audit_logs fk_audit_logs_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT fk_audit_logs_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_destination_id_destinations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_destination_id_destinations FOREIGN KEY (destination_id) REFERENCES public.destinations(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_event_id_events; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_event_id_events FOREIGN KEY (event_id) REFERENCES public.events(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_routing_rule_id_routing_rules; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_routing_rule_id_routing_rules FOREIGN KEY (routing_rule_id) REFERENCES public.routing_rules(id) ON DELETE SET NULL;


--
-- Name: destinations fk_destinations_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.destinations
    ADD CONSTRAINT fk_destinations_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: events fk_events_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT fk_events_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: events fk_events_source_id_sources; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT fk_events_source_id_sources FOREIGN KEY (source_id) REFERENCES public.sources(id) ON DELETE CASCADE;


--
-- Name: outbox_events fk_outbox_events_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.outbox_events
    ADD CONSTRAINT fk_outbox_events_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: routing_rules fk_routing_rules_destination_id_destinations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT fk_routing_rules_destination_id_destinations FOREIGN KEY (destination_id) REFERENCES public.destinations(id) ON DELETE CASCADE;


--
-- Name: routing_rules fk_routing_rules_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT fk_routing_rules_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: routing_rules fk_routing_rules_source_id_sources; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT fk_routing_rules_source_id_sources FOREIGN KEY (source_id) REFERENCES public.sources(id) ON DELETE CASCADE;


--
-- Name: sources fk_sources_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT fk_sources_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: users fk_users_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- PostgreSQL database dump complete
--

\unrestrict sqihz0uOMQYdbgFanJjO6QtcuOjZFLe5FQehoWIyZdxKGwwxGB1TVPMCkZAZVZf

---
-- PostgreSQL database dump
--

\restrict sqihz0uOMQYdbgFanJjO6QtcuOjZFLe5FQehoWIyZdxKGwwxGB1TVPMCkZAZVZf

-- Dumped from database version 16.15
-- Dumped by pg_dump version 16.15

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: alembic_version; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.alembic_version (
    version_num character varying(32) NOT NULL
);


ALTER TABLE public.alembic_version OWNER TO postgres;

--
-- Name: api_keys; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.api_keys (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    prefix character varying(32) NOT NULL,
    key_hash character varying(64) NOT NULL,
    scopes json NOT NULL,
    expires_at timestamp with time zone,
    revoked_at timestamp with time zone,
    last_used_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.api_keys OWNER TO postgres;

--
-- Name: audit_logs; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.audit_logs (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    actor_type character varying(32) NOT NULL,
    actor_id uuid,
    action character varying(100) NOT NULL,
    resource_type character varying(100) NOT NULL,
    resource_id character varying(100),
    metadata json NOT NULL,
    request_id character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.audit_logs OWNER TO postgres;

--
-- Name: deliveries; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.deliveries (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    event_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    routing_rule_id uuid,
    delivery_mode character varying(16) DEFAULT 'live'::character varying NOT NULL,
    status character varying(32) DEFAULT 'pending'::character varying NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone,
    last_error text,
    delivered_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.deliveries OWNER TO postgres;

--
-- Name: destinations; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.destinations (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    url character varying(2048) NOT NULL,
    method character varying(10) DEFAULT 'POST'::character varying NOT NULL,
    timeout_seconds integer DEFAULT 10 NOT NULL,
    retry_policy character varying(32) DEFAULT 'exponential'::character varying NOT NULL,
    max_attempts integer DEFAULT 5 NOT NULL,
    rate_limit_per_minute integer,
    headers_encrypted text,
    version integer DEFAULT 1 NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.destinations OWNER TO postgres;

--
-- Name: events; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.events (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    source_id uuid NOT NULL,
    provider character varying(32) DEFAULT 'generic'::character varying NOT NULL,
    external_event_id character varying(255),
    event_type character varying(255) NOT NULL,
    occurred_at timestamp with time zone NOT NULL,
    idempotency_key character varying(255) NOT NULL,
    payload jsonb NOT NULL,
    raw_body bytea NOT NULL,
    status character varying(32) DEFAULT 'received'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.events OWNER TO postgres;

--
-- Name: organizations; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.organizations (
    id uuid NOT NULL,
    name character varying(255) NOT NULL,
    slug character varying(100) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.organizations OWNER TO postgres;

--
-- Name: outbox_events; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.outbox_events (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    aggregate_type character varying(64) NOT NULL,
    aggregate_id uuid NOT NULL,
    event_type character varying(128) NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    status character varying(32) DEFAULT 'pending'::character varying NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    dispatched_at timestamp with time zone,
    attempts integer DEFAULT 0 NOT NULL,
    last_error text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.outbox_events OWNER TO postgres;

--
-- Name: routing_rules; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.routing_rules (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    source_id uuid,
    destination_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    event_type_pattern character varying(255) DEFAULT '*'::character varying NOT NULL,
    conditions jsonb DEFAULT '[]'::jsonb NOT NULL,
    priority integer DEFAULT 0 NOT NULL,
    stop_on_match boolean DEFAULT false NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.routing_rules OWNER TO postgres;

--
-- Name: sources; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.sources (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    slug character varying(100) NOT NULL,
    description text,
    signing_secret_encrypted text NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    max_payload_bytes integer DEFAULT 1048576 NOT NULL
);


ALTER TABLE public.sources OWNER TO postgres;

--
-- Name: users; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.users (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    email character varying(320) NOT NULL,
    name character varying(255),
    role character varying(32) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    password_hash character varying(255),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.users OWNER TO postgres;

--
-- Name: alembic_version alembic_version_pkc; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.alembic_version
    ADD CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num);


--
-- Name: api_keys pk_api_keys; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT pk_api_keys PRIMARY KEY (id);


--
-- Name: audit_logs pk_audit_logs; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT pk_audit_logs PRIMARY KEY (id);


--
-- Name: deliveries pk_deliveries; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT pk_deliveries PRIMARY KEY (id);


--
-- Name: destinations pk_destinations; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.destinations
    ADD CONSTRAINT pk_destinations PRIMARY KEY (id);


--
-- Name: events pk_events; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT pk_events PRIMARY KEY (id);


--
-- Name: organizations pk_organizations; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT pk_organizations PRIMARY KEY (id);


--
-- Name: outbox_events pk_outbox_events; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.outbox_events
    ADD CONSTRAINT pk_outbox_events PRIMARY KEY (id);


--
-- Name: routing_rules pk_routing_rules; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT pk_routing_rules PRIMARY KEY (id);


--
-- Name: sources pk_sources; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT pk_sources PRIMARY KEY (id);


--
-- Name: users pk_users; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT pk_users PRIMARY KEY (id);


--
-- Name: api_keys uq_api_keys_prefix; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT uq_api_keys_prefix UNIQUE (prefix);


--
-- Name: events uq_events_org_id_source_id_idempotency_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT uq_events_org_id_source_id_idempotency_key UNIQUE (org_id, source_id, idempotency_key);


--
-- Name: organizations uq_organizations_slug; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT uq_organizations_slug UNIQUE (slug);


--
-- Name: outbox_events uq_outbox_events_aggregate_type_aggregate_id_event_type; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.outbox_events
    ADD CONSTRAINT uq_outbox_events_aggregate_type_aggregate_id_event_type UNIQUE (aggregate_type, aggregate_id, event_type);


--
-- Name: sources uq_sources_org_id_slug; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT uq_sources_org_id_slug UNIQUE (org_id, slug);


--
-- Name: users uq_users_org_id_email; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT uq_users_org_id_email UNIQUE (org_id, email);


--
-- Name: ix_api_keys_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_api_keys_org_id ON public.api_keys USING btree (org_id);


--
-- Name: ix_api_keys_user_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_api_keys_user_id ON public.api_keys USING btree (user_id);


--
-- Name: ix_audit_logs_org_id_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_audit_logs_org_id_created_at ON public.audit_logs USING btree (org_id, created_at);


--
-- Name: ix_deliveries_destination_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_destination_id ON public.deliveries USING btree (destination_id);


--
-- Name: ix_deliveries_event_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_event_id ON public.deliveries USING btree (event_id);


--
-- Name: ix_deliveries_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_org_id ON public.deliveries USING btree (org_id);


--
-- Name: ix_deliveries_org_id_status_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_org_id_status_created_at ON public.deliveries USING btree (org_id, status, created_at);


--
-- Name: ix_destinations_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_destinations_org_id ON public.destinations USING btree (org_id);


--
-- Name: ix_destinations_org_id_deleted_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_destinations_org_id_deleted_at ON public.destinations USING btree (org_id, deleted_at);


--
-- Name: ix_events_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_org_id ON public.events USING btree (org_id);


--
-- Name: ix_events_org_id_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_org_id_created_at ON public.events USING btree (org_id, created_at);


--
-- Name: ix_events_source_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_source_id ON public.events USING btree (source_id);


--
-- Name: ix_events_source_id_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_source_id_created_at ON public.events USING btree (source_id, created_at);


--
-- Name: ix_outbox_events_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_outbox_events_org_id ON public.outbox_events USING btree (org_id);


--
-- Name: ix_outbox_events_org_id_status; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_outbox_events_org_id_status ON public.outbox_events USING btree (org_id, status);


--
-- Name: ix_outbox_events_status_available_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_outbox_events_status_available_at ON public.outbox_events USING btree (status, available_at);


--
-- Name: ix_routing_rules_destination_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_destination_id ON public.routing_rules USING btree (destination_id);


--
-- Name: ix_routing_rules_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id ON public.routing_rules USING btree (org_id);


--
-- Name: ix_routing_rules_org_id_deleted_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id_deleted_at ON public.routing_rules USING btree (org_id, deleted_at);


--
-- Name: ix_routing_rules_org_id_enabled_priority; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id_enabled_priority ON public.routing_rules USING btree (org_id, enabled, priority);


--
-- Name: ix_routing_rules_org_id_source_id_enabled; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id_source_id_enabled ON public.routing_rules USING btree (org_id, source_id, enabled);


--
-- Name: ix_routing_rules_source_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_source_id ON public.routing_rules USING btree (source_id);


--
-- Name: ix_sources_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_sources_org_id ON public.sources USING btree (org_id);


--
-- Name: ix_sources_org_id_deleted_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_sources_org_id_deleted_at ON public.sources USING btree (org_id, deleted_at);


--
-- Name: ix_users_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_users_org_id ON public.users USING btree (org_id);


--
-- Name: uq_deliveries_event_id_destination_id_live; Type: INDEX; Schema: public; Owner: postgres
--

CREATE UNIQUE INDEX uq_deliveries_event_id_destination_id_live ON public.deliveries USING btree (event_id, destination_id) WHERE ((delivery_mode)::text = 'live'::text);


--
-- Name: api_keys fk_api_keys_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT fk_api_keys_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: api_keys fk_api_keys_user_id_users; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT fk_api_keys_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: audit_logs fk_audit_logs_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT fk_audit_logs_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_destination_id_destinations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_destination_id_destinations FOREIGN KEY (destination_id) REFERENCES public.destinations(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_event_id_events; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_event_id_events FOREIGN KEY (event_id) REFERENCES public.events(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_routing_rule_id_routing_rules; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_routing_rule_id_routing_rules FOREIGN KEY (routing_rule_id) REFERENCES public.routing_rules(id) ON DELETE SET NULL;


--
-- Name: destinations fk_destinations_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.destinations
    ADD CONSTRAINT fk_destinations_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: events fk_events_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT fk_events_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: events fk_events_source_id_sources; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT fk_events_source_id_sources FOREIGN KEY (source_id) REFERENCES public.sources(id) ON DELETE CASCADE;


--
-- Name: outbox_events fk_outbox_events_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.outbox_events
    ADD CONSTRAINT fk_outbox_events_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: routing_rules fk_routing_rules_destination_id_destinations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT fk_routing_rules_destination_id_destinations FOREIGN KEY (destination_id) REFERENCES public.destinations(id) ON DELETE CASCADE;


--
-- Name: routing_rules fk_routing_rules_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT fk_routing_rules_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: routing_rules fk_routing_rules_source_id_sources; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT fk_routing_rules_source_id_sources FOREIGN KEY (source_id) REFERENCES public.sources(id) ON DELETE CASCADE;


--
-- Name: sources fk_sources_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT fk_sources_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: users fk_users_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- PostgreSQL database dump complete
--

\unrestrict sqihz0uOMQYdbgFanJjO6QtcuOjZFLe5FQehoWIyZdxKGwwxGB1TVPMCkZAZVZf

--
-- PostgreSQL database dump
--

\restrict sqihz0uOMQYdbgFanJjO6QtcuOjZFLe5FQehoWIyZdxKGwwxGB1TVPMCkZAZVZf

-- Dumped from database version 16.15
-- Dumped by pg_dump version 16.15

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: alembic_version; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.alembic_version (
    version_num character varying(32) NOT NULL
);


ALTER TABLE public.alembic_version OWNER TO postgres;

--
-- Name: api_keys; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.api_keys (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    prefix character varying(32) NOT NULL,
    key_hash character varying(64) NOT NULL,
    scopes json NOT NULL,
    expires_at timestamp with time zone,
    revoked_at timestamp with time zone,
    last_used_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.api_keys OWNER TO postgres;

--
-- Name: audit_logs; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.audit_logs (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    actor_type character varying(32) NOT NULL,
    actor_id uuid,
    action character varying(100) NOT NULL,
    resource_type character varying(100) NOT NULL,
    resource_id character varying(100),
    metadata json NOT NULL,
    request_id character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.audit_logs OWNER TO postgres;

--
-- Name: deliveries; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.deliveries (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    event_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    routing_rule_id uuid,
    delivery_mode character varying(16) DEFAULT 'live'::character varying NOT NULL,
    status character varying(32) DEFAULT 'pending'::character varying NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone,
    last_error text,
    delivered_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.deliveries OWNER TO postgres;

--
-- Name: destinations; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.destinations (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    url character varying(2048) NOT NULL,
    method character varying(10) DEFAULT 'POST'::character varying NOT NULL,
    timeout_seconds integer DEFAULT 10 NOT NULL,
    retry_policy character varying(32) DEFAULT 'exponential'::character varying NOT NULL,
    max_attempts integer DEFAULT 5 NOT NULL,
    rate_limit_per_minute integer,
    headers_encrypted text,
    version integer DEFAULT 1 NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.destinations OWNER TO postgres;

--
-- Name: events; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.events (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    source_id uuid NOT NULL,
    provider character varying(32) DEFAULT 'generic'::character varying NOT NULL,
    external_event_id character varying(255),
    event_type character varying(255) NOT NULL,
    occurred_at timestamp with time zone NOT NULL,
    idempotency_key character varying(255) NOT NULL,
    payload jsonb NOT NULL,
    raw_body bytea NOT NULL,
    status character varying(32) DEFAULT 'received'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.events OWNER TO postgres;

--
-- Name: organizations; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.organizations (
    id uuid NOT NULL,
    name character varying(255) NOT NULL,
    slug character varying(100) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.organizations OWNER TO postgres;

--
-- Name: outbox_events; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.outbox_events (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    aggregate_type character varying(64) NOT NULL,
    aggregate_id uuid NOT NULL,
    event_type character varying(128) NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    status character varying(32) DEFAULT 'pending'::character varying NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    dispatched_at timestamp with time zone,
    attempts integer DEFAULT 0 NOT NULL,
    last_error text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.outbox_events OWNER TO postgres;

--
-- Name: routing_rules; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.routing_rules (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    source_id uuid,
    destination_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    event_type_pattern character varying(255) DEFAULT '*'::character varying NOT NULL,
    conditions jsonb DEFAULT '[]'::jsonb NOT NULL,
    priority integer DEFAULT 0 NOT NULL,
    stop_on_match boolean DEFAULT false NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.routing_rules OWNER TO postgres;

--
-- Name: sources; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.sources (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    slug character varying(100) NOT NULL,
    description text,
    signing_secret_encrypted text NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    max_payload_bytes integer DEFAULT 1048576 NOT NULL
);


ALTER TABLE public.sources OWNER TO postgres;

--
-- Name: users; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.users (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    email character varying(320) NOT NULL,
    name character varying(255),
    role character varying(32) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    password_hash character varying(255),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.users OWNER TO postgres;

--
-- Name: alembic_version alembic_version_pkc; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.alembic_version
    ADD CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num);


--
-- Name: api_keys pk_api_keys; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT pk_api_keys PRIMARY KEY (id);


--
-- Name: audit_logs pk_audit_logs; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT pk_audit_logs PRIMARY KEY (id);


--
-- Name: deliveries pk_deliveries; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT pk_deliveries PRIMARY KEY (id);


--
-- Name: destinations pk_destinations; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.destinations
    ADD CONSTRAINT pk_destinations PRIMARY KEY (id);


--
-- Name: events pk_events; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT pk_events PRIMARY KEY (id);


--
-- Name: organizations pk_organizations; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT pk_organizations PRIMARY KEY (id);


--
-- Name: outbox_events pk_outbox_events; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.outbox_events
    ADD CONSTRAINT pk_outbox_events PRIMARY KEY (id);


--
-- Name: routing_rules pk_routing_rules; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT pk_routing_rules PRIMARY KEY (id);


--
-- Name: sources pk_sources; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT pk_sources PRIMARY KEY (id);


--
-- Name: users pk_users; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT pk_users PRIMARY KEY (id);


--
-- Name: api_keys uq_api_keys_prefix; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT uq_api_keys_prefix UNIQUE (prefix);


--
-- Name: events uq_events_org_id_source_id_idempotency_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT uq_events_org_id_source_id_idempotency_key UNIQUE (org_id, source_id, idempotency_key);


--
-- Name: organizations uq_organizations_slug; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT uq_organizations_slug UNIQUE (slug);


--
-- Name: outbox_events uq_outbox_events_aggregate_type_aggregate_id_event_type; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.outbox_events
    ADD CONSTRAINT uq_outbox_events_aggregate_type_aggregate_id_event_type UNIQUE (aggregate_type, aggregate_id, event_type);


--
-- Name: sources uq_sources_org_id_slug; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT uq_sources_org_id_slug UNIQUE (org_id, slug);


--
-- Name: users uq_users_org_id_email; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT uq_users_org_id_email UNIQUE (org_id, email);


--
-- Name: ix_api_keys_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_api_keys_org_id ON public.api_keys USING btree (org_id);


--
-- Name: ix_api_keys_user_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_api_keys_user_id ON public.api_keys USING btree (user_id);


--
-- Name: ix_audit_logs_org_id_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_audit_logs_org_id_created_at ON public.audit_logs USING btree (org_id, created_at);


--
-- Name: ix_deliveries_destination_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_destination_id ON public.deliveries USING btree (destination_id);


--
-- Name: ix_deliveries_event_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_event_id ON public.deliveries USING btree (event_id);


--
-- Name: ix_deliveries_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_org_id ON public.deliveries USING btree (org_id);


--
-- Name: ix_deliveries_org_id_status_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_org_id_status_created_at ON public.deliveries USING btree (org_id, status, created_at);


--
-- Name: ix_destinations_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_destinations_org_id ON public.destinations USING btree (org_id);


--
-- Name: ix_destinations_org_id_deleted_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_destinations_org_id_deleted_at ON public.destinations USING btree (org_id, deleted_at);


--
-- Name: ix_events_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_org_id ON public.events USING btree (org_id);


--
-- Name: ix_events_org_id_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_org_id_created_at ON public.events USING btree (org_id, created_at);


--
-- Name: ix_events_source_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_source_id ON public.events USING btree (source_id);


--
-- Name: ix_events_source_id_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_source_id_created_at ON public.events USING btree (source_id, created_at);


--
-- Name: ix_outbox_events_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_outbox_events_org_id ON public.outbox_events USING btree (org_id);


--
-- Name: ix_outbox_events_org_id_status; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_outbox_events_org_id_status ON public.outbox_events USING btree (org_id, status);


--
-- Name: ix_outbox_events_status_available_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_outbox_events_status_available_at ON public.outbox_events USING btree (status, available_at);


--
-- Name: ix_routing_rules_destination_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_destination_id ON public.routing_rules USING btree (destination_id);


--
-- Name: ix_routing_rules_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id ON public.routing_rules USING btree (org_id);


--
-- Name: ix_routing_rules_org_id_deleted_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id_deleted_at ON public.routing_rules USING btree (org_id, deleted_at);


--
-- Name: ix_routing_rules_org_id_enabled_priority; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id_enabled_priority ON public.routing_rules USING btree (org_id, enabled, priority);


--
-- Name: ix_routing_rules_org_id_source_id_enabled; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id_source_id_enabled ON public.routing_rules USING btree (org_id, source_id, enabled);


--
-- Name: ix_routing_rules_source_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_source_id ON public.routing_rules USING btree (source_id);


--
-- Name: ix_sources_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_sources_org_id ON public.sources USING btree (org_id);


--
-- Name: ix_sources_org_id_deleted_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_sources_org_id_deleted_at ON public.sources USING btree (org_id, deleted_at);


--
-- Name: ix_users_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_users_org_id ON public.users USING btree (org_id);


--
-- Name: uq_deliveries_event_id_destination_id_live; Type: INDEX; Schema: public; Owner: postgres
--

CREATE UNIQUE INDEX uq_deliveries_event_id_destination_id_live ON public.deliveries USING btree (event_id, destination_id) WHERE ((delivery_mode)::text = 'live'::text);


--
-- Name: api_keys fk_api_keys_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT fk_api_keys_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: api_keys fk_api_keys_user_id_users; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT fk_api_keys_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: audit_logs fk_audit_logs_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT fk_audit_logs_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_destination_id_destinations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_destination_id_destinations FOREIGN KEY (destination_id) REFERENCES public.destinations(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_event_id_events; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_event_id_events FOREIGN KEY (event_id) REFERENCES public.events(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_routing_rule_id_routing_rules; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_routing_rule_id_routing_rules FOREIGN KEY (routing_rule_id) REFERENCES public.routing_rules(id) ON DELETE SET NULL;


--
-- Name: destinations fk_destinations_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.destinations
    ADD CONSTRAINT fk_destinations_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: events fk_events_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT fk_events_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: events fk_events_source_id_sources; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT fk_events_source_id_sources FOREIGN KEY (source_id) REFERENCES public.sources(id) ON DELETE CASCADE;


--
-- Name: outbox_events fk_outbox_events_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.outbox_events
    ADD CONSTRAINT fk_outbox_events_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: routing_rules fk_routing_rules_destination_id_destinations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT fk_routing_rules_destination_id_destinations FOREIGN KEY (destination_id) REFERENCES public.destinations(id) ON DELETE CASCADE;


--
-- Name: routing_rules fk_routing_rules_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT fk_routing_rules_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: routing_rules fk_routing_rules_source_id_sources; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT fk_routing_rules_source_id_sources FOREIGN KEY (source_id) REFERENCES public.sources(id) ON DELETE CASCADE;


--
-- Name: sources fk_sources_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT fk_sources_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: users fk_users_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- PostgreSQL database dump complete
--

\unrestrict sqihz0uOMQYdbgFanJjO6QtcuOjZFLe5FQehoWIyZdxKGwwxGB1TVPMCkZAZVZf

--
-- PostgreSQL database dump
--

\restrict sqihz0uOMQYdbgFanJjO6QtcuOjZFLe5FQehoWIyZdxKGwwxGB1TVPMCkZAZVZf

-- Dumped from database version 16.15
-- Dumped by pg_dump version 16.15

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: alembic_version; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.alembic_version (
    version_num character varying(32) NOT NULL
);


ALTER TABLE public.alembic_version OWNER TO postgres;

--
-- Name: api_keys; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.api_keys (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    prefix character varying(32) NOT NULL,
    key_hash character varying(64) NOT NULL,
    scopes json NOT NULL,
    expires_at timestamp with time zone,
    revoked_at timestamp with time zone,
    last_used_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.api_keys OWNER TO postgres;

--
-- Name: audit_logs; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.audit_logs (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    actor_type character varying(32) NOT NULL,
    actor_id uuid,
    action character varying(100) NOT NULL,
    resource_type character varying(100) NOT NULL,
    resource_id character varying(100),
    metadata json NOT NULL,
    request_id character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.audit_logs OWNER TO postgres;

--
-- Name: deliveries; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.deliveries (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    event_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    routing_rule_id uuid,
    delivery_mode character varying(16) DEFAULT 'live'::character varying NOT NULL,
    status character varying(32) DEFAULT 'pending'::character varying NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone,
    last_error text,
    delivered_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.deliveries OWNER TO postgres;

--
-- Name: destinations; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.destinations (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    url character varying(2048) NOT NULL,
    method character varying(10) DEFAULT 'POST'::character varying NOT NULL,
    timeout_seconds integer DEFAULT 10 NOT NULL,
    retry_policy character varying(32) DEFAULT 'exponential'::character varying NOT NULL,
    max_attempts integer DEFAULT 5 NOT NULL,
    rate_limit_per_minute integer,
    headers_encrypted text,
    version integer DEFAULT 1 NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.destinations OWNER TO postgres;

--
-- Name: events; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.events (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    source_id uuid NOT NULL,
    provider character varying(32) DEFAULT 'generic'::character varying NOT NULL,
    external_event_id character varying(255),
    event_type character varying(255) NOT NULL,
    occurred_at timestamp with time zone NOT NULL,
    idempotency_key character varying(255) NOT NULL,
    payload jsonb NOT NULL,
    raw_body bytea NOT NULL,
    status character varying(32) DEFAULT 'received'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.events OWNER TO postgres;

--
-- Name: organizations; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.organizations (
    id uuid NOT NULL,
    name character varying(255) NOT NULL,
    slug character varying(100) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.organizations OWNER TO postgres;

--
-- Name: outbox_events; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.outbox_events (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    aggregate_type character varying(64) NOT NULL,
    aggregate_id uuid NOT NULL,
    event_type character varying(128) NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    status character varying(32) DEFAULT 'pending'::character varying NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    dispatched_at timestamp with time zone,
    attempts integer DEFAULT 0 NOT NULL,
    last_error text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.outbox_events OWNER TO postgres;

--
-- Name: routing_rules; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.routing_rules (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    source_id uuid,
    destination_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    event_type_pattern character varying(255) DEFAULT '*'::character varying NOT NULL,
    conditions jsonb DEFAULT '[]'::jsonb NOT NULL,
    priority integer DEFAULT 0 NOT NULL,
    stop_on_match boolean DEFAULT false NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.routing_rules OWNER TO postgres;

--
-- Name: sources; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.sources (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    slug character varying(100) NOT NULL,
    description text,
    signing_secret_encrypted text NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    max_payload_bytes integer DEFAULT 1048576 NOT NULL
);


ALTER TABLE public.sources OWNER TO postgres;

--
-- Name: users; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.users (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    email character varying(320) NOT NULL,
    name character varying(255),
    role character varying(32) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    password_hash character varying(255),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.users OWNER TO postgres;

--
-- Name: alembic_version alembic_version_pkc; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.alembic_version
    ADD CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num);


--
-- Name: api_keys pk_api_keys; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT pk_api_keys PRIMARY KEY (id);


--
-- Name: audit_logs pk_audit_logs; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT pk_audit_logs PRIMARY KEY (id);


--
-- Name: deliveries pk_deliveries; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT pk_deliveries PRIMARY KEY (id);


--
-- Name: destinations pk_destinations; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.destinations
    ADD CONSTRAINT pk_destinations PRIMARY KEY (id);


--
-- Name: events pk_events; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT pk_events PRIMARY KEY (id);


--
-- Name: organizations pk_organizations; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT pk_organizations PRIMARY KEY (id);


--
-- Name: outbox_events pk_outbox_events; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.outbox_events
    ADD CONSTRAINT pk_outbox_events PRIMARY KEY (id);


--
-- Name: routing_rules pk_routing_rules; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT pk_routing_rules PRIMARY KEY (id);


--
-- Name: sources pk_sources; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT pk_sources PRIMARY KEY (id);


--
-- Name: users pk_users; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT pk_users PRIMARY KEY (id);


--
-- Name: api_keys uq_api_keys_prefix; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT uq_api_keys_prefix UNIQUE (prefix);


--
-- Name: events uq_events_org_id_source_id_idempotency_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT uq_events_org_id_source_id_idempotency_key UNIQUE (org_id, source_id, idempotency_key);


--
-- Name: organizations uq_organizations_slug; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT uq_organizations_slug UNIQUE (slug);


--
-- Name: outbox_events uq_outbox_events_aggregate_type_aggregate_id_event_type; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.outbox_events
    ADD CONSTRAINT uq_outbox_events_aggregate_type_aggregate_id_event_type UNIQUE (aggregate_type, aggregate_id, event_type);


--
-- Name: sources uq_sources_org_id_slug; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT uq_sources_org_id_slug UNIQUE (org_id, slug);


--
-- Name: users uq_users_org_id_email; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT uq_users_org_id_email UNIQUE (org_id, email);


--
-- Name: ix_api_keys_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_api_keys_org_id ON public.api_keys USING btree (org_id);


--
-- Name: ix_api_keys_user_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_api_keys_user_id ON public.api_keys USING btree (user_id);


--
-- Name: ix_audit_logs_org_id_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_audit_logs_org_id_created_at ON public.audit_logs USING btree (org_id, created_at);


--
-- Name: ix_deliveries_destination_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_destination_id ON public.deliveries USING btree (destination_id);


--
-- Name: ix_deliveries_event_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_event_id ON public.deliveries USING btree (event_id);


--
-- Name: ix_deliveries_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_org_id ON public.deliveries USING btree (org_id);


--
-- Name: ix_deliveries_org_id_status_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_org_id_status_created_at ON public.deliveries USING btree (org_id, status, created_at);


--
-- Name: ix_destinations_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_destinations_org_id ON public.destinations USING btree (org_id);


--
-- Name: ix_destinations_org_id_deleted_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_destinations_org_id_deleted_at ON public.destinations USING btree (org_id, deleted_at);


--
-- Name: ix_events_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_org_id ON public.events USING btree (org_id);


--
-- Name: ix_events_org_id_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_org_id_created_at ON public.events USING btree (org_id, created_at);


--
-- Name: ix_events_source_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_source_id ON public.events USING btree (source_id);


--
-- Name: ix_events_source_id_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_source_id_created_at ON public.events USING btree (source_id, created_at);


--
-- Name: ix_outbox_events_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_outbox_events_org_id ON public.outbox_events USING btree (org_id);


--
-- Name: ix_outbox_events_org_id_status; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_outbox_events_org_id_status ON public.outbox_events USING btree (org_id, status);


--
-- Name: ix_outbox_events_status_available_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_outbox_events_status_available_at ON public.outbox_events USING btree (status, available_at);


--
-- Name: ix_routing_rules_destination_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_destination_id ON public.routing_rules USING btree (destination_id);


--
-- Name: ix_routing_rules_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id ON public.routing_rules USING btree (org_id);


--
-- Name: ix_routing_rules_org_id_deleted_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id_deleted_at ON public.routing_rules USING btree (org_id, deleted_at);


--
-- Name: ix_routing_rules_org_id_enabled_priority; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id_enabled_priority ON public.routing_rules USING btree (org_id, enabled, priority);


--
-- Name: ix_routing_rules_org_id_source_id_enabled; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id_source_id_enabled ON public.routing_rules USING btree (org_id, source_id, enabled);


--
-- Name: ix_routing_rules_source_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_source_id ON public.routing_rules USING btree (source_id);


--
-- Name: ix_sources_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_sources_org_id ON public.sources USING btree (org_id);


--
-- Name: ix_sources_org_id_deleted_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_sources_org_id_deleted_at ON public.sources USING btree (org_id, deleted_at);


--
-- Name: ix_users_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_users_org_id ON public.users USING btree (org_id);


--
-- Name: uq_deliveries_event_id_destination_id_live; Type: INDEX; Schema: public; Owner: postgres
--

CREATE UNIQUE INDEX uq_deliveries_event_id_destination_id_live ON public.deliveries USING btree (event_id, destination_id) WHERE ((delivery_mode)::text = 'live'::text);


--
-- Name: api_keys fk_api_keys_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT fk_api_keys_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: api_keys fk_api_keys_user_id_users; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT fk_api_keys_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: audit_logs fk_audit_logs_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT fk_audit_logs_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_destination_id_destinations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_destination_id_destinations FOREIGN KEY (destination_id) REFERENCES public.destinations(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_event_id_events; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_event_id_events FOREIGN KEY (event_id) REFERENCES public.events(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_routing_rule_id_routing_rules; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_routing_rule_id_routing_rules FOREIGN KEY (routing_rule_id) REFERENCES public.routing_rules(id) ON DELETE SET NULL;


--
-- Name: destinations fk_destinations_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.destinations
    ADD CONSTRAINT fk_destinations_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: events fk_events_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT fk_events_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: events fk_events_source_id_sources; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT fk_events_source_id_sources FOREIGN KEY (source_id) REFERENCES public.sources(id) ON DELETE CASCADE;


--
-- Name: outbox_events fk_outbox_events_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.outbox_events
    ADD CONSTRAINT fk_outbox_events_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: routing_rules fk_routing_rules_destination_id_destinations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT fk_routing_rules_destination_id_destinations FOREIGN KEY (destination_id) REFERENCES public.destinations(id) ON DELETE CASCADE;


--
-- Name: routing_rules fk_routing_rules_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT fk_routing_rules_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: routing_rules fk_routing_rules_source_id_sources; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT fk_routing_rules_source_id_sources FOREIGN KEY (source_id) REFERENCES public.sources(id) ON DELETE CASCADE;


--
-- Name: sources fk_sources_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT fk_sources_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: users fk_users_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- PostgreSQL database dump complete
--

\unrestrict sqihz0uOMQYdbgFanJjO6QtcuOjZFLe5FQehoWIyZdxKGwwxGB1TVPMCkZAZVZf


-- PostgreSQL database dump
--

\restrict sqihz0uOMQYdbgFanJjO6QtcuOjZFLe5FQehoWIyZdxKGwwxGB1TVPMCkZAZVZf

-- Dumped from database version 16.15
-- Dumped by pg_dump version 16.15

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: alembic_version; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.alembic_version (
    version_num character varying(32) NOT NULL
);


ALTER TABLE public.alembic_version OWNER TO postgres;

--
-- Name: api_keys; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.api_keys (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    prefix character varying(32) NOT NULL,
    key_hash character varying(64) NOT NULL,
    scopes json NOT NULL,
    expires_at timestamp with time zone,
    revoked_at timestamp with time zone,
    last_used_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.api_keys OWNER TO postgres;

--
-- Name: audit_logs; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.audit_logs (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    actor_type character varying(32) NOT NULL,
    actor_id uuid,
    action character varying(100) NOT NULL,
    resource_type character varying(100) NOT NULL,
    resource_id character varying(100),
    metadata json NOT NULL,
    request_id character varying(128),
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.audit_logs OWNER TO postgres;

--
-- Name: deliveries; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.deliveries (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    event_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    routing_rule_id uuid,
    delivery_mode character varying(16) DEFAULT 'live'::character varying NOT NULL,
    status character varying(32) DEFAULT 'pending'::character varying NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone,
    last_error text,
    delivered_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.deliveries OWNER TO postgres;

--
-- Name: destinations; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.destinations (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    url character varying(2048) NOT NULL,
    method character varying(10) DEFAULT 'POST'::character varying NOT NULL,
    timeout_seconds integer DEFAULT 10 NOT NULL,
    retry_policy character varying(32) DEFAULT 'exponential'::character varying NOT NULL,
    max_attempts integer DEFAULT 5 NOT NULL,
    rate_limit_per_minute integer,
    headers_encrypted text,
    version integer DEFAULT 1 NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.destinations OWNER TO postgres;

--
-- Name: events; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.events (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    source_id uuid NOT NULL,
    provider character varying(32) DEFAULT 'generic'::character varying NOT NULL,
    external_event_id character varying(255),
    event_type character varying(255) NOT NULL,
    occurred_at timestamp with time zone NOT NULL,
    idempotency_key character varying(255) NOT NULL,
    payload jsonb NOT NULL,
    raw_body bytea NOT NULL,
    status character varying(32) DEFAULT 'received'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.events OWNER TO postgres;

--
-- Name: organizations; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.organizations (
    id uuid NOT NULL,
    name character varying(255) NOT NULL,
    slug character varying(100) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.organizations OWNER TO postgres;

--
-- Name: outbox_events; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.outbox_events (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    aggregate_type character varying(64) NOT NULL,
    aggregate_id uuid NOT NULL,
    event_type character varying(128) NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    status character varying(32) DEFAULT 'pending'::character varying NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    dispatched_at timestamp with time zone,
    attempts integer DEFAULT 0 NOT NULL,
    last_error text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.outbox_events OWNER TO postgres;

--
-- Name: routing_rules; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.routing_rules (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    source_id uuid,
    destination_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    event_type_pattern character varying(255) DEFAULT '*'::character varying NOT NULL,
    conditions jsonb DEFAULT '[]'::jsonb NOT NULL,
    priority integer DEFAULT 0 NOT NULL,
    stop_on_match boolean DEFAULT false NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.routing_rules OWNER TO postgres;

--
-- Name: sources; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.sources (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    slug character varying(100) NOT NULL,
    description text,
    signing_secret_encrypted text NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    deleted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    max_payload_bytes integer DEFAULT 1048576 NOT NULL
);


ALTER TABLE public.sources OWNER TO postgres;

--
-- Name: users; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.users (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    email character varying(320) NOT NULL,
    name character varying(255),
    role character varying(32) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    password_hash character varying(255),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.users OWNER TO postgres;

--
-- Name: alembic_version alembic_version_pkc; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.alembic_version
    ADD CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num);


--
-- Name: api_keys pk_api_keys; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT pk_api_keys PRIMARY KEY (id);


--
-- Name: audit_logs pk_audit_logs; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT pk_audit_logs PRIMARY KEY (id);


--
-- Name: deliveries pk_deliveries; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT pk_deliveries PRIMARY KEY (id);


--
-- Name: destinations pk_destinations; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.destinations
    ADD CONSTRAINT pk_destinations PRIMARY KEY (id);


--
-- Name: events pk_events; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT pk_events PRIMARY KEY (id);


--
-- Name: organizations pk_organizations; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT pk_organizations PRIMARY KEY (id);


--
-- Name: outbox_events pk_outbox_events; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.outbox_events
    ADD CONSTRAINT pk_outbox_events PRIMARY KEY (id);


--
-- Name: routing_rules pk_routing_rules; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT pk_routing_rules PRIMARY KEY (id);


--
-- Name: sources pk_sources; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT pk_sources PRIMARY KEY (id);


--
-- Name: users pk_users; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT pk_users PRIMARY KEY (id);


--
-- Name: api_keys uq_api_keys_prefix; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT uq_api_keys_prefix UNIQUE (prefix);


--
-- Name: events uq_events_org_id_source_id_idempotency_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT uq_events_org_id_source_id_idempotency_key UNIQUE (org_id, source_id, idempotency_key);


--
-- Name: organizations uq_organizations_slug; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT uq_organizations_slug UNIQUE (slug);


--
-- Name: outbox_events uq_outbox_events_aggregate_type_aggregate_id_event_type; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.outbox_events
    ADD CONSTRAINT uq_outbox_events_aggregate_type_aggregate_id_event_type UNIQUE (aggregate_type, aggregate_id, event_type);


--
-- Name: sources uq_sources_org_id_slug; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT uq_sources_org_id_slug UNIQUE (org_id, slug);


--
-- Name: users uq_users_org_id_email; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT uq_users_org_id_email UNIQUE (org_id, email);


--
-- Name: ix_api_keys_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_api_keys_org_id ON public.api_keys USING btree (org_id);


--
-- Name: ix_api_keys_user_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_api_keys_user_id ON public.api_keys USING btree (user_id);


--
-- Name: ix_audit_logs_org_id_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_audit_logs_org_id_created_at ON public.audit_logs USING btree (org_id, created_at);


--
-- Name: ix_deliveries_destination_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_destination_id ON public.deliveries USING btree (destination_id);


--
-- Name: ix_deliveries_event_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_event_id ON public.deliveries USING btree (event_id);


--
-- Name: ix_deliveries_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_org_id ON public.deliveries USING btree (org_id);


--
-- Name: ix_deliveries_org_id_status_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_deliveries_org_id_status_created_at ON public.deliveries USING btree (org_id, status, created_at);


--
-- Name: ix_destinations_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_destinations_org_id ON public.destinations USING btree (org_id);


--
-- Name: ix_destinations_org_id_deleted_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_destinations_org_id_deleted_at ON public.destinations USING btree (org_id, deleted_at);


--
-- Name: ix_events_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_org_id ON public.events USING btree (org_id);


--
-- Name: ix_events_org_id_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_org_id_created_at ON public.events USING btree (org_id, created_at);


--
-- Name: ix_events_source_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_source_id ON public.events USING btree (source_id);


--
-- Name: ix_events_source_id_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_events_source_id_created_at ON public.events USING btree (source_id, created_at);


--
-- Name: ix_outbox_events_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_outbox_events_org_id ON public.outbox_events USING btree (org_id);


--
-- Name: ix_outbox_events_org_id_status; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_outbox_events_org_id_status ON public.outbox_events USING btree (org_id, status);


--
-- Name: ix_outbox_events_status_available_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_outbox_events_status_available_at ON public.outbox_events USING btree (status, available_at);


--
-- Name: ix_routing_rules_destination_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_destination_id ON public.routing_rules USING btree (destination_id);


--
-- Name: ix_routing_rules_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id ON public.routing_rules USING btree (org_id);


--
-- Name: ix_routing_rules_org_id_deleted_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id_deleted_at ON public.routing_rules USING btree (org_id, deleted_at);


--
-- Name: ix_routing_rules_org_id_enabled_priority; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id_enabled_priority ON public.routing_rules USING btree (org_id, enabled, priority);


--
-- Name: ix_routing_rules_org_id_source_id_enabled; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_org_id_source_id_enabled ON public.routing_rules USING btree (org_id, source_id, enabled);


--
-- Name: ix_routing_rules_source_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_routing_rules_source_id ON public.routing_rules USING btree (source_id);


--
-- Name: ix_sources_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_sources_org_id ON public.sources USING btree (org_id);


--
-- Name: ix_sources_org_id_deleted_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_sources_org_id_deleted_at ON public.sources USING btree (org_id, deleted_at);


--
-- Name: ix_users_org_id; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_users_org_id ON public.users USING btree (org_id);


--
-- Name: uq_deliveries_event_id_destination_id_live; Type: INDEX; Schema: public; Owner: postgres
--

CREATE UNIQUE INDEX uq_deliveries_event_id_destination_id_live ON public.deliveries USING btree (event_id, destination_id) WHERE ((delivery_mode)::text = 'live'::text);


--
-- Name: api_keys fk_api_keys_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT fk_api_keys_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: api_keys fk_api_keys_user_id_users; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT fk_api_keys_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: audit_logs fk_audit_logs_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT fk_audit_logs_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_destination_id_destinations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_destination_id_destinations FOREIGN KEY (destination_id) REFERENCES public.destinations(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_event_id_events; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_event_id_events FOREIGN KEY (event_id) REFERENCES public.events(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: deliveries fk_deliveries_routing_rule_id_routing_rules; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.deliveries
    ADD CONSTRAINT fk_deliveries_routing_rule_id_routing_rules FOREIGN KEY (routing_rule_id) REFERENCES public.routing_rules(id) ON DELETE SET NULL;


--
-- Name: destinations fk_destinations_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.destinations
    ADD CONSTRAINT fk_destinations_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: events fk_events_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT fk_events_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: events fk_events_source_id_sources; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.events
    ADD CONSTRAINT fk_events_source_id_sources FOREIGN KEY (source_id) REFERENCES public.sources(id) ON DELETE CASCADE;


--
-- Name: outbox_events fk_outbox_events_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.outbox_events
    ADD CONSTRAINT fk_outbox_events_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: routing_rules fk_routing_rules_destination_id_destinations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT fk_routing_rules_destination_id_destinations FOREIGN KEY (destination_id) REFERENCES public.destinations(id) ON DELETE CASCADE;


--
-- Name: routing_rules fk_routing_rules_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT fk_routing_rules_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: routing_rules fk_routing_rules_source_id_sources; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.routing_rules
    ADD CONSTRAINT fk_routing_rules_source_id_sources FOREIGN KEY (source_id) REFERENCES public.sources(id) ON DELETE CASCADE;


--
-- Name: sources fk_sources_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.sources
    ADD CONSTRAINT fk_sources_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: users fk_users_org_id_organizations; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- PostgreSQL database dump complete
--

\unrestrict sqihz0uOMQYdbgFanJjO6QtcuOjZFLe5FQehoWIyZdxKGwwxGB1TVPMCkZAZVZf

