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
- A large funnel upload lab with drag-and-drop or file picker staging for up to 12 PDFs or images (25 MB each).
- A sample batch button and animated per-file travel through the funnel into Faculty, Department, Students, or Needs Review containers. The moving card keeps its identity until it lands; reduced-motion and Skip animations are supported.
- Staff and Student **preview** views that filter the sample interface.
- An interactive knowledge graph with named relationships between PDFs, people and a project; search, filters, zoom, connection explanations and connected PDF navigation.

All records and dashboard counts are sample data. Preview role switching is not authentication or authorization. OCR, production classification, protected previews, versions, immutable audit and server-enforced permissions require a backend.

The graph also uses illustrative sample links. Production relationships must be verified and permission-scoped by the backend before being sent to the browser.

## Upload demo behavior

The upload lab currently routes files by **filename-based dummy rules**, clearly labeled in the UI. Unknown or sensitive-looking filenames go to Needs Review. Files stay in browser memory only and are not sent to a server. Replace `classifyDemo` in `src/UploadLab.tsx` with authoritative, permission-scoped backend results before production use.
