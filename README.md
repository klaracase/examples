# klaracase examples

Ready-to-use examples for the klaracase API and klaracase open-weights models.

klaracase holds German court decisions, German statutes and German administrative guidance (for example BMF letters). It covers German law only. The API returns sources with a citation (Fundstelle) and a link to each source. Website: https://klaracase.de

klaracase is a research tool. It gives no legal advice and does not replace a lawyer's review. Open every source and read the original text before you use it.

**Deutsch:** Dieses Repository sammelt fertige Beispiele für die klaracase API (zum Beispiel Flows für n8n) sowie lokale Integrationen für offene klaracase-Modelle wie `klaracase/beleg-ocr-0.8b` für Paperless-ngx. Jedes Beispiel liegt in einem eigenen Ordner mit Anleitung. Die Anleitungen im Ordner sind auf Englisch, mit kurzer deutscher Zusammenfassung. Die Tutorials finden Sie unter https://klaracase.de/tutorials, die Dokumentation zur API unter https://klaracase.de/docs.

## Examples

| Example | What it does | Tool |
| --- | --- | --- |
| [`n8n-gmail-legal-email-triage`](n8n-gmail-legal-email-triage) | Reads Gmail messages that carry a legal question, searches klaracase with the subject line, and saves a draft reply with the sources (Fundstelle and link). It sends nothing. | n8n, Gmail |
| [`paperless-ngx-beleg-ocr`](paperless-ngx-beleg-ocr) | Runs `klaracase/beleg-ocr-0.8b` 100% locally and offline (`711 MiB`, CPU-only) as a Paperless-ngx post-consume hook and backfill CLI to extract invoices, bank statements (`S`/`H`), receipts, and payroll slips into native Paperless fields, custom fields, tags, and notes. | Paperless-ngx, llama.cpp |

More examples will follow, each in its own folder.

## Get an API token

Offline open-weights model examples such as [`paperless-ngx-beleg-ocr`](paperless-ngx-beleg-ocr) (`klaracase/beleg-ocr-0.8b`) run 100% locally and need **no klaracase account and no API token**.

For examples that call the klaracase legal research API:

1. Create an account at https://klaracase.de.
2. Create an API token with the `search` ability in the API token settings of your account.
3. Store the token in the credential store of your tool. Never write it into a flow, a file or a commit.

The API reference is at https://klaracase.de/docs.

## Costs

- **Offline open-weights model examples (`klaracase/beleg-ocr-0.8b`):** 0 credits and 0.00 EUR per page. Everything runs locally on your own machine with no cloud calls.
- **klaracase legal research API examples:** The API uses credits:
  - One search costs 1 credit.
  - The same search again in the same credit period costs 0.
  - A search with no hits costs 0.
  - When your credits run out, the API answers with status 402 and charges nothing.

New accounts get free starter credits. Check https://klaracase.de/docs for the current terms.

## Propose an example

Open an issue with the title of the example, the tool you want to use, and the task it should solve. A pull request with a new folder is welcome too.

Each example folder needs:

- a search-friendly folder name, for example `n8n-gmail-legal-email-triage`,
- a `README.md` that says what it does, what was tested and what it costs,
- no secrets, no real credential ids and no client data.

## Privacy

- **Offline model examples:** Zero documents or requests are sent to klaracase or any cloud service.
- **API examples:** Only the text that you send in a query goes to klaracase. Never send client names or confidential text in a query. Each example README says which text it sends.

## License

MIT. See [LICENSE](LICENSE).
