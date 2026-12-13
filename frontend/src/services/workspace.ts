import axios from 'axios';
import { useQuery } from '@tanstack/react-query';
import { useOutletContext } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import api from './api';

export type Role = 'owner' | 'administrator' | 'coordinator' | 'interviewer' | 'viewer' | 'student';
export type Organization = {
  id: string;
  slug: string;
  name: string;
  kind: 'academic' | 'company' | 'training';
  active: boolean;
  practice_enabled: boolean;
  website?: string | null;
  institution_details?: string | null;
  deleted_at?: string | null;
};
export type Workspace = Organization & { role: Role; can_manage_members: boolean };
export type Access = {
  user_id: string; platform_admin: boolean; can_start_personal_interview: boolean; organizations: Workspace[];
};
export type RosterStudent = {
  id: string; user_id: string | null; email: string; active: boolean; display_name: string | null; student_number: string | null;
  department: string | null; semester: number | null; year_of_study: number | null; graduation_year: number | null;
  source: string;
  has_resume: boolean;
};
export type StudentRecordFields = Pick<RosterStudent,
  'email' | 'active' | 'display_name' | 'student_number' | 'department' | 'semester' | 'year_of_study' | 'graduation_year'>;
export type StudentRosterPage = { items: RosterStudent[]; next_offset: number | null; departments: string[]; graduation_years: number[] };
export type OrganizationStudentDetails = RosterStudent & {
  enrolled_at: string; education: string | null; skills: string | null; experience: string | null;
  professional_url: string | null;
  resumes: { id: string; filename: string; preferred: boolean; parsing_status: string }[];
};

export function usesWorkspaceSidebar(pathname: string) {
  return /^\/(?:workspaces|platform|organization|student|sessions)(?:\/|$)/.test(pathname);
}

export function useWorkspaceAccess() {
  const { user } = useAuth();
  return useQuery({
    queryKey: ['workspace-access', user?.id],
    queryFn: async ({ signal }) => (await api.get<Access>('/workspaces', { signal })).data,
    enabled: Boolean(user),
  });
}

export function useWorkspaceContext() {
  return useOutletContext<Access>();
}

export function validationIssues(error: unknown): { field: string | undefined; message: string }[] {
  const detail: unknown = axios.isAxiosError(error) ? error.response?.data?.detail : undefined;
  if (!Array.isArray(detail)) return [];
  return detail.flatMap((issue: unknown) => {
    if (!issue || typeof issue !== 'object' || !('msg' in issue) || typeof issue.msg !== 'string') return [];
    const path = 'loc' in issue && Array.isArray(issue.loc) ? issue.loc : [];
    return [{field: typeof path[1] === 'string' ? path[1] : undefined, message: issue.msg}];
  });
}

export function errorMessage(error: unknown) {
  if (axios.isAxiosError(error)) {
    const detail: unknown = error.response?.data?.detail;
    if (typeof detail === 'string') return detail;
    const issues = validationIssues(error);
    if (issues.length) {
      return issues.map(({field, message}) => field ? `${field.replaceAll('_', ' ')} — ${message}` : message).join('. ');
    }
    if (error.response?.status === 422) return 'Check the form fields and try again.';
  }
  return 'The request could not be completed. Try again.';
}

export const fieldClass = 'field-control';
export const buttonClass = 'primary-action px-4 py-2 text-sm disabled:opacity-50';
export const accountIdPattern = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

export function formatInTimezone(instant: string, timeZone: string, { showTimeZone = false } = {}) {
  return new Intl.DateTimeFormat(undefined, {
    timeZone, year: 'numeric', month: 'short', day: 'numeric',
    hour: 'numeric', minute: '2-digit', timeZoneName: showTimeZone ? 'short' : undefined,
  }).format(new Date(instant));
}

export async function downloadDocument(path: string, filename: string) {
  const response = await api.get<Blob>(path, { responseType: 'blob' });
  const url = URL.createObjectURL(response.data);
  const link = document.createElement('a');
  link.href = url;
  const disposition: unknown = response.headers['content-disposition'];
  const encodedFilename = typeof disposition === 'string' && disposition.match(/filename\*=UTF-8''([^;]+)/i);
  const quotedFilename = typeof disposition === 'string' && disposition.match(/filename="([^"]+)"/i);
  link.download = encodedFilename ? decodeURIComponent(encodedFilename[1]) : quotedFilename ? quotedFilename[1] : filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
