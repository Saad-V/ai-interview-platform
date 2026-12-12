import { Download } from 'lucide-react';

export default function RosterTemplateDownload() {
  return <a
    className="inline-flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm font-medium hover:bg-surface"
    href={import.meta.env.BASE_URL + 'student-roster-template.xlsx'}
    download="student-roster-template.xlsx"
  >
    <Download size={16} aria-hidden="true" />
    Download Excel template
  </a>;
}
