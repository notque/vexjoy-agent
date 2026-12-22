# German IT security: Grundschutz, KRITIS, NIS2

Use for the German federal or state government, critical infrastructure operators, and companies in NIS2 sectors. This finds code and infrastructure gaps in a pull request. It is not a compliance audit. Check current legal texts before you state a duty as fact.

## Grundschutz++

Published April 1, 2026; mandatory from about 2028. Catalog: `BSI-Bund/Stand-der-Technik-Bibliothek` on GitHub.

- Machine-readable JSON (OSCAL 1.1.3) in place of the static PDF.
- 985 consolidated requirements in 19 process practices, from 6,567 sub-requirements in 113 modules.
- Continuous releases, with mappings to ISO 27001:2022 and NIS2. It adds cloud, containers, Zero Trust, and AI.

## NIS2UmsuCG

In force December 6, 2025, with no transition period. It widens the scope from about 4,500 to about 29,000 entities.

| Type | Size | Penalty cap |
|------|------|-------------|
| Essential | 250 or more staff, or over EUR 50M turnover | EUR 10M or 2% of global turnover |
| Important | 50 or more staff, or over EUR 10M turnover | EUR 7M or 1.4% of global turnover |
| Critical facility | KRITIS thresholds, kept from the old law | KRITIS and NIS2 duties together |

- Incident reports to BSI: first notice in 24 hours, follow-up in 72 hours, final report in 1 month.
- BSI registration is due within 3 months. The portal opened January 6, 2026.
- Attack detection is mandatory for critical facilities and recommended for the rest.
- DORA takes precedence for financial entities.

## What to look for in a change

| Gap | Where to look |
|---|---|
| No SBOM for a deployed artifact | CI: a CycloneDX or SPDX step |
| No automated CVE scan or patch deadline | CI, dependency bot config |
| Incident alerts with no path that meets 24 hours | Alert routing and escalation |
| Shared admin credentials, remote maintenance without MFA or logging | Terraform, Helm, bastion and VPN config |
| Flat network, no isolation of critical systems | Network policies, security groups |
| Backups that are not isolated, or never restored in a test | Backup jobs, runbooks |
| Cryptography outside BSI TR-02102 | TLS and crypto config |

Name the framework a finding belongs to.
