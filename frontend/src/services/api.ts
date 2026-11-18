import axios, { type InternalAxiosRequestConfig } from 'axios';

const TOKEN_STORAGE_KEY = 'aiin_access_token';
const AUTH_ENDPOINTS = ['/auth/login', '/auth/register', '/auth/refresh', '/auth/logout'];

type RetriableRequestConfig = InternalAxiosRequestConfig & { _retriedAfterRefresh?: boolean };

const api = axios.create({
  baseURL: import.meta.env.VITE_API_URL || '/api/v1',
  withCredentials: true,
  headers: {
    Accept: 'application/json',
  },
});

let refreshInFlight: Promise<string> | null = null;

function isAuthEndpoint(url: string | undefined): boolean {
  return Boolean(url && AUTH_ENDPOINTS.some((endpoint) => url.includes(endpoint)));
}

function clearAuthentication(): void {
  const hadAccessToken = Boolean(localStorage.getItem(TOKEN_STORAGE_KEY));
  localStorage.removeItem(TOKEN_STORAGE_KEY);
  if (hadAccessToken) {
    window.dispatchEvent(new Event('aiin:auth-expired'));
  }
}

api.interceptors.request.use((config) => {
  const token = localStorage.getItem(TOKEN_STORAGE_KEY);
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

api.interceptors.response.use(
  (response) => response,
  async (error: unknown) => {
    if (!axios.isAxiosError(error) || error.response?.status !== 401 || !error.config) {
      return Promise.reject(error);
    }

    const originalRequest = error.config as RetriableRequestConfig;
    if (originalRequest._retriedAfterRefresh || isAuthEndpoint(originalRequest.url)) {
      return Promise.reject(error);
    }

    originalRequest._retriedAfterRefresh = true;

    try {
      if (!refreshInFlight) {
        refreshInFlight = api
          .post<{ access_token: string }>('/auth/refresh')
          .then(({ data }) => {
            localStorage.setItem(TOKEN_STORAGE_KEY, data.access_token);
            return data.access_token;
          })
          .finally(() => {
            refreshInFlight = null;
          });
      }

      const accessToken = await refreshInFlight;
      originalRequest.headers.Authorization = `Bearer ${accessToken}`;
      return api(originalRequest);
    } catch (refreshError) {
      if (
        axios.isAxiosError(refreshError) &&
        (refreshError.response?.status === 401 || refreshError.response?.status === 403)
      ) {
        clearAuthentication();
      }
      return Promise.reject(refreshError);
    }
  },
);

export default api;
