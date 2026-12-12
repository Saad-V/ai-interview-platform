export interface AuthUser {
  id: string;
  email: string;
  account_type: 'legacy' | 'student' | 'organization';
}

export interface AuthResponse {
  access_token: string;
  token_type: 'bearer';
  user: AuthUser;
  workspace_slug?: string | null;
}

export interface Credentials {
  email: string;
  password: string;
}

export type OrganizationSignup = {
  email: string;
  organization_name: string;
  organization_kind: 'academic' | 'company' | 'training';
  website?: string;
  institution_details?: string;
};

export type InvitationAuthResponse = AuthResponse & { destination: string; interview_invitation: boolean; interview_token?: string | null };
