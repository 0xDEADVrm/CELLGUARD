# Legal, privacy & ethical considerations (India)

> **This is an engineering summary, not legal advice.** Every item marked ⚖ needs verification by a qualified
> Indian legal professional before CELLGUARD is used with real data, deployed for an organisation or offered as
> a service. Laws, rules and notifications change; check the current text.

## 1. Design position

CELLGUARD is built for **authorized research, education and defensive security**. To keep it lawful by construction:

* All bundled data are **synthetic** (3GPP test PLMN 001-01, fictitious locations) and are labelled SIMULATED.
* It **cannot transmit** RF, jam, spoof, operate a rogue base station or intercept communications. Spectrum
  analysis accepts only synthetic signals or **receive-only recordings that the uploader declares authorized**,
  with an authorization reference.
* MITM and attack demonstrations run only in-process or on 127.0.0.1, against the platform's own toy services
  and an ephemeral lab PKI.
* No real subscriber identifiers (IMSI/IMEI/MSISDN), content or location of individuals are collected or processed.
  Test identities are synthetic, and lab IPs come from RFC 5737/1918 ranges.
* Forensic cases require an **authorization reference** and a stated purpose and scope.
* **Source localization** estimates the location of a *transmitter* from receive-only measurements at tower
  monitors. It does not identify a person and has no input for subscriber identifiers. Its output is an estimate
  with a stated uncertainty, not proof of who operated the device. Real-data solves require an authorization
  reference. The intended use is defensive interference and rogue-transmitter hunting, followed by on-site
  verification by the network operator, the WPC/DoT monitoring organisation or law enforcement.

## 2. Relevant legislation

| Law | Why it matters for CELLGUARD | Engineering response | Needs professional verification ⚖ |
|---|---|---|---|
| **Telecommunications Act, 2023** (and rules notified under it) | Regulates telecommunication equipment, spectrum use and interception. It prohibits unauthorised interception and the possession or use of equipment that blocks signals, and requires authorisation for radio equipment and spectrum use. | No transmit, jamming or interception capability. Receive-only, authorized data only. | ⚖ Whether a receive-only SDR used for measurements needs a licence or authorisation (e.g. via WPC/DoT); which rules under the Act are in force; equipment-possession requirements |
| **Information Technology Act, 2000** (as amended) | §43/§66 unauthorised access and damage; §69 interception and monitoring only by authorised agencies; §72/72A confidentiality; §43A and the SPDI Rules where still applicable. | The lab touches only the platform's own services. RBAC, audit and encryption in transit. No access to third-party systems. | ⚖ Whether the security-monitoring features need specific authorisation when pointed at an organisation's own network; interaction with CERT-In directions (2022) on incident reporting and log retention (180 days) |
| **Digital Personal Data Protection Act, 2023** and the DPDP Rules, 2025 | If any field data contains personal data (e.g. device identifiers, precise location of individuals), the organisation is a Data Fiduciary with notice and consent, purpose-limitation, security safeguard, breach-notification and erasure duties. | Data minimisation (no subscriber identifiers in the schema); purpose and authorization on cases; access control; audit; deletion is possible for non-evidence data. | ⚖ Lawful basis for any field measurements; whether drive-test locations can identify individuals; retention periods versus evidence-preservation duties; applicability of the Rules' phased commencement dates |
| **Bharatiya Sakshya Adhiniyam, 2023** (BSA; replaces the Indian Evidence Act, 1872) | Electronic records are admissible subject to the conditions in **Section 63** (corresponding to the old §65B), including a certificate in the prescribed form (Schedule). It sets out the requirements on the device, its regular use, and an expert/responsible-person certificate. | Hash at acquisition, chain of custody, tool and version, UTC time and time source, signed manifest, all exportable for the certificate. | ⚖ Exact certificate format and who must sign; whether CELLGUARD's records meet "proper working condition" requirements; admissibility of the synthetic/lab outputs (expected: none; they are training material) |
| **Bharatiya Nagarik Suraksha Sanhita, 2023** (BNSS) | Procedure for search, seizure and the electronic-evidence chain when an investigation is formal. | Custody log and audit trail support documentation. | ⚖ SOP alignment with BNSS procedures (e.g. videography of search/seizure) |
| **Source localization of transmitters** (Telecommunications Act, 2023; Indian Wireless Telegraphy Act, 1933 and WPC/DoT spectrum-monitoring practice; DPDP Act) | Locating an interfering or unauthorised transmitter is a spectrum-management and network-security activity. Applied to a device carried by a person, a location estimate could become personal data or surveillance. | Receive-only; estimates transmitters only; no subscriber identifiers; uncertainty always shown; authorization reference required for real measurements; results enter the audited alert and case workflow. | ⚖ Who may lawfully run receive-only multi-site monitoring, and on which bands; whether operator tower data may be used for this; whether a location estimate tied to an incident is personal data under DPDP; hand-over procedure to the regulator or police; evidentiary value of a statistical estimate (expected: investigative lead only) |
| **DoT / TRAI requirements** | Licensing conditions for telecom service providers (lawful-interception obligations rest with licensed TSPs, not tools like this); TRAI regulations on QoS measurement and data. WPC wing for radio equipment. | CELLGUARD does not interface with operator networks or lawful-interception systems. | ⚖ Whether any QoS/measurement data from operators may be used and published; licence conditions if partnering with a TSP |

## 3. Ethical safeguards built into the product

1. **Suspicion is not an accusation.** Every alert begins as `UNCLASSIFIED_OBSERVATION`, and the UI explains that
   an anomaly score is not a probability of attack. A rogue-cell indicator becomes HIGH only when several
   independent indicators corroborate it, and still needs analyst confirmation.
2. **Honest accuracy.** Only reproducible metrics are published, with confidence intervals and the statement that
   they come from a synthetic benchmark.
3. **Hash ≠ authenticity.** The UI, reports and bundle verifier all state that a SHA-256 match shows integrity
   relative to the acquisition copy only. It does not show authorship, truth or admissibility.
4. **Provenance everywhere.** Every observation carries source, data status, method and timestamp.
5. **An estimate is not a location fact.** A localization result always comes with its 95% ellipse, quality
   (good / ambiguous / inconsistent / weak) and the reasons. When the geometry allows two answers, both are shown.
   The ground truth of synthetic runs is hidden unless the analyst asks for it.

6. **Live data from your own devices only.**
   * Live mode accepts data only from registered receive-only sensors carrying an authorization reference: your own
     phone's modem reports, and SDR power sweeps.
   * It does not collect IMSI/IMEI/MSISDN or decode any traffic.
   * A phone's location is personal data of its user, so register only devices whose users have been informed.
   * Telecommunications Act, 2023: owning or operating radio *receivers* may still need authorization or
     licensing for some equipment or bands. Confirm before deploying SDR sensors.
7. **Monitoring your own platform users.**
   * The User Activity log records what each account does in CELLGUARD. It does not record anything the user does
     outside CELLGUARD.
   * Users are notified at sign-in.
   * Under the DPDP Act, 2023, keep the purpose (security, accountability, forensic integrity) documented, the
     retention limited, and access restricted to administrators. Confirm employee-monitoring notices with counsel.

## 4. Before any real-world use: checklist ⚖

- [ ] Written authorization defining scope, purpose, data types, locations and duration.
- [ ] Legal opinion on licensing for any receive-only RF hardware.
- [ ] For source localization on real signals: written mandate (e.g. from the operator or regulator), the bands
      covered, a hand-over SOP, and a rule never to act on an estimate without on-site confirmation.
- [ ] DPDP assessment: notice and consent or another lawful basis, retention, data-principal rights, breach
      process, Data Protection Officer if applicable.
- [ ] Forensic SOP aligned with BSA §63 certification and BNSS procedures; trained personnel.
- [ ] CERT-In reporting process for qualifying incidents (6-hour reporting direction).
- [ ] Ethics review if the work is academic research involving people or their devices.
- [ ] Live sensors: device-owner consent or notice for phone location data, receiver licensing check, written
      authorization per device (recorded as `authorization_ref`).
- [ ] User-activity monitoring: written notice to users (shown at sign-in), retention period (`activity_days`),
      and who may review it.
