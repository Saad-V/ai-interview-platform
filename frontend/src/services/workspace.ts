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
};
export type Workspace = Organization & { role: Role; can_manage_members: boolean };
export type Access = { user_id: string; platform_admin: boolean; organizations: Workspace[] };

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

export function errorMessage(error: unknown) {
  if (axios.isAxiosError(error)) {
    const detail: unknown = error.response?.data?.detail;
    if (typeof detail === 'string') return detail;
    if (error.response?.status === 422) return 'Check the form fields and try again.';
  }
  return 'The request could not be completed. Try again.';
}

export const fieldClass = 'w-full rounded-md border border-border bg-background px-3 py-2 text-sm';
export const buttonClass = 'primary-action px-4 py-2 text-sm disabled:opacity-50';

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
