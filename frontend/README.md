# Folio — Smart Department Document Hub frontend

A minimalist React and TypeScript frontend prototype for the Smart Department Document Hub challenge.

## Run locally

```bash
npm install
npm run dev
```

Build and type-check with `npm run build` and `npx tsc --noEmit`.

## What works

- Responsive overview, navigation, document table, local search, group filter and sample CSV export.
- Multi-file staging by picker or drag and drop, with file type and 25 MB size checks.
- A restrained intake animation, batch status, retry after submission failure, and reduced-motion support.
- Staff and Student **preview** views that filter the sample interface.
- An interactive knowledge graph with named relationships between PDFs, people and a project; search, filters, zoom, connection explanations and connected PDF navigation.

All records and dashboard counts are sample data. Preview role switching is not authentication or authorization. OCR, classification, protected previews, versions, immutable audit and server-enforced permissions require a backend.

The graph also uses illustrative sample links. Production relationships must be verified and permission-scoped by the backend before being sent to the browser.

## Optional upload API

Set `VITE_API_BASE_URL` to submit staged files. The frontend calls `POST /batches` with a manifest of `{ clientFileId, filename }`, expects an `{ id }` response, then posts each file as multipart form data to `POST /batches/:id/files`. These endpoints follow the *proposed* contract in the supplied frontend blueprint and may need adaptation to the implemented backend. The interface never assigns a category without a server result.
