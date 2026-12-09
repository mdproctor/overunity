---
layout: post
title: "Schema-Driven Config: When the Extension Points Design Themselves"
date: 2026-12-09
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [wizard, schema, json-schema, config, deploy, architecture]
series: issue-47-backend-config-deploy
---

# Schema-Driven Config: When the Extension Points Design Themselves

The overunity wizard had a problem I've seen before in every plugin system I've worked on: hard-coded forms that break every time you add a backend. The build config editor had fields for `javaVersion` and `nodeVersion` right there in the template — meaning if you added a Gradle provider, you'd go edit the form. If you added an Upstash counter backend, you'd go edit the form again. The dashboard config was a separate form. The publish config was another. Each backend category had its own bespoke component, and none of them knew about each other.

The fix was to make the extensions describe themselves. Each backend implementation and each build provider now ships a `config-schema.json` — a JSON Schema document declaring what configuration it needs. Cloudflare's dashboard backend declares a URL, a token secret, and a debounce interval in seconds. The npm provider declares a node-version field. The `none` implementations declare empty schemas. Twenty-two files, each one small and self-contained.

At build time, a webpack plugin scans all those schemas and composes them into category-level `oneOf` schemas with `const` discriminators. The wizard never mentions any specific backend by name. It renders whatever the schema says.

![Schema composition pipeline — config-schema.json files flow through the webpack plugin into a composed manifest that schema-form renders at runtime](images/schema-composition-pipeline.svg)

This demanded a data model rethink. The old `BuildConfig` was a typed interface with sixteen explicit properties in camelCase. It's now `Record<string, unknown>` with kebab-case keys that match the YAML output directly — no translation layer. The old `BackendRef` carried its entire config inline. It's now a thin pointer (`infraId`) to an `InfraConfig` instance that lives in a shared infrastructure pool. Multiple topologies can share the same Cloudflare dashboard — which is how it actually works in production. The separation between "what infrastructure exists" and "which topology uses it" was implicit before; now it's structural.

![Data model before and after — typed BuildConfig and fat BackendRef become a schema-driven record and a thin infraId pointer to shared InfraConfig](images/infra-data-model-before-after.svg)

The migration from v1 to v2 handles the camelCase-to-kebab conversion, extracts the discriminator value from inline configs to become the `implementation` field, and creates `InfraConfig` instances for every existing `BackendRef`. It's deliberately non-clever about sharing detection — if two topologies happened to have identical dashboard configs, they each get their own `InfraConfig`. Users can consolidate through the sidebar later.

The wizard's step 4 ("Configure") became seven sub-steps: Build Config, Dashboard, Publish, Events, Storage, Counter, Secrets. Each one renders a `<schema-form>` component that handles `oneOf` discriminator switching — select a different implementation and the form fields change. Below the form, backends with deployable infrastructure show a `<deploy-progress>` component: a step-by-step deployment workflow where each step is idempotent and passes context to the next. The Cloudflare provider's five steps — check auth, create KV namespace, deploy Worker, generate write token, verify endpoint — accumulate context so the KV namespace ID flows from step 2 into step 3 without hardcoded assumptions.

In browser mode (no Electron, no shell access), the deploy steps that need the CLI show the command with a copy button and wait for the user to click "Done". This is an honest design about what browser mode can and can't do — there's no pretence of running `wrangler deploy` from a web page.

The infrastructure sidebar — previously a "Coming soon" stub — now lists every configured `InfraConfig` with status badges. Click one and you're in its `<backend-config>` form with the right composed schema, pre-filled. The same component that renders in the wizard renders in management mode.

The thing I find satisfying about this is that adding a new backend is now pure data. Create a folder, drop in `backend.sh` and `config-schema.json`, optionally add `deploy.ts`. The webpack plugin picks it up. The wizard renders it. No form code to write.
