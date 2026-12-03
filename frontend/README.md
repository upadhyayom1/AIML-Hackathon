# CampusVault — Smart Department Document Hub frontend

A minimalist React and TypeScript frontend prototype for the Smart Department Document Hub challenge.

## Run locally

```bash
npm install
npm run dev
```

Build and type-check with `npm run build` and `npx tsc --noEmit`.

## What works

- Responsive overview, navigation, document table, local search, group filter and sample CSV export.
- A large funnel upload lab with drag-and-drop or file picker staging for up to 12 PDFs or images (25 MB each).
- Staff and Student **preview** views that filter the sample interface.
- An interactive knowledge graph with named relationships between PDFs, people and a project; search, filters, zoom, connection explanations and connected PDF navigation.

All records and dashboard counts are sample data. Preview role switching is not authentication or authorization. OCR, production classification, protected previews, versions, immutable audit and server-enforced permissions require a backend.

The graph also uses illustrative sample links. Production relationships must be verified and permission-scoped by the backend before being sent to the browser.

## Upload processing

Files float above the intake until Upload is pressed. The page signs in through the backend, posts the selected files together, and polls each accepted job. Completed documents are delivered to the cylinder matching their backend group or review status. The API defaults to `http://localhost:8000/api`. Set `VITE_API_BASE_URL` to use another instance. Both the API and processing worker must be running.
