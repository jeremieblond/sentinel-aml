# Limitations

Sentinel AML V2 is an educational demonstration. It must not be used to monitor real customers. This page is not legal advice.

## Data protection (GDPR)

- Use synthetic data only. The application has no retention limits, no erasure function and no register of processing. Imported transactions, decisions and audit entries cannot be changed or deleted one by one, on purpose, which would conflict with some data subject rights if the data were real.
- Real use would need, at least: a legal basis, a data protection impact assessment (GDPR Article 35), retention rules, access management, and safeguards for decisions based solely on automated processing (Article 22).
- When an LLM is connected, the evidence file leaves the computer and goes to the provider. Customer names are left out and account numbers are masked, but this is pseudonymisation, not anonymisation: customer references, amounts, dates, payment references and the text of attached PDFs are sent. Long numbers in free text are masked; names in free text are not.

## AML rules

- The application implements no law. The thresholds, the score, the "sufficient evidence" policy and the two-person rule are illustrative choices, not regulatory requirements.
- It does not decide whether a suspicion exists, whether a report is due, or whether a customer may be informed. It files nothing with any authority. These decisions belong to the institution and its compliance function.
- There is no sanctions, PEP or adverse media screening, no beneficial ownership check and no network analysis across customers.
- The EU framework is changing: Regulation (EU) 2024/1624 applies from 10 July 2027 ([European Parliament summary](https://oeil.europarl.europa.eu/oeil/en/document-summary?id=1785526)). Any real project must check the rules in force in its own country.

## Detection and score

- Results have not been measured on real cases. There is no known detection rate or false-positive rate.
- The synthetic data was written to show the rules. Good results on it prove that the software works, not that it detects money laundering.
- The score is a weighted sum chosen by hand. It is not a probability and must not be presented as one.
- Statistical indicators need history. A new customer gets fewer of them, which does not mean lower risk.
- Exchange rates are fixed in the configuration. Dates without a time count as midnight, which can affect the order of same-day transactions.
- Each customer is analysed alone. A scheme spread over several customers is not linked.
- If a time zone is given, the date is converted to UTC. Without one, it is kept as written.

## AI reliability

- An LLM can misread evidence. The validator rejects invented references, numbers and dates, verdicts, probabilities and legal claims. It cannot recognise every wrong sentence: a statement without a number, or a real number used in the wrong context, can pass. The analyst must compare the text with the evidence.
- The instruction detector uses patterns in English and, partly, French. New wording, other languages or images can escape it. The other protections do not depend on it: the AI has no tools and no database access, the score is calculated before the AI is called, and the database refuses a status change without a human decision.
- The conduct checks are also pattern-based and can reject a correct answer. In that case the application tries once more, then shows the template briefing.
- No live LLM was called while this version was tested. Test your own provider and model before a demonstration.

## Security

- Four shared demo accounts with one password. No individual accounts, no two-factor sign-in, no password reset.
- Made for one computer: plain HTTP on localhost. Exposing it on a network would need at least HTTPS, secure cookies and real user management.
- The database is not encrypted. The hash chain shows partial edits of the audit trail, but a person with full access to the file could rebuild the whole chain. Production systems send audit entries to a separate, protected system.
- An administrator can reset the case data in one click. This is a demo feature; the audit trail is kept.
- Uploads are limited in type, size and rows, and PDFs are read in a separate process with a time limit. They are not scanned for viruses.
- Detection runs inside the web request. About 45,000 transactions from 400 customers took 25 seconds on a two-core test machine; larger volumes need a background job and another database.
