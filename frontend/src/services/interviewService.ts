import { isAxiosError } from 'axios';
import api from './api';
import type {
  InterviewSessionCreate,
  InterviewSessionResponse,
  QuestionResponse,
  SubmitAnswerRequest,
  SubmitAnswerResponse,
  StartPreparationResponse,
} from '../types/interview';

export const interviewService = {
  createSession: async (data: InterviewSessionCreate): Promise<InterviewSessionResponse> => {
    const response = await api.post<InterviewSessionResponse>('/interview-sessions/', data);
    return response.data;
  },

  startPreparation: async (sessionId: string): Promise<StartPreparationResponse> => {
    const response = await api.post<StartPreparationResponse>(
      `/interview-sessions/${sessionId}/start`, undefined, { timeout: 360_000 }
    );
    return response.data;
  },

  beginInterview: async (sessionId: string): Promise<QuestionResponse> => {
    const response = await api.post<QuestionResponse>(
      `/interview-sessions/${sessionId}/begin`
    );
    return response.data;
  },

  submitAnswer: async (sessionId: string, answer: SubmitAnswerRequest): Promise<SubmitAnswerResponse> => {
    const response = await api.post<SubmitAnswerResponse>(
      `/interview-sessions/${sessionId}/answer`,
      answer,
    );
    return response.data;
  },
};

type InterviewErrorBody = { detail?: string | { code?: string; message?: string } };

export function getInterviewError(error: unknown, fallback: string) {
  if (!isAxiosError<InterviewErrorBody>(error)) {
    return { message: fallback, aiUnavailable: false };
  }

  const detail = error.response?.data?.detail;
  const aiUnavailable = error.response?.status === 503 &&
    typeof detail === 'object' && detail?.code === 'ai_unavailable';
  if (aiUnavailable) {
    return { message: detail.message || fallback, aiUnavailable };
  }
  if (error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT') {
    return { message: 'Preparation timed out. Retry this session to check whether it finished or restart preparation.', aiUnavailable };
  }
  if (!error.response) {
    return { message: 'The server response could not be confirmed. Please try again.', aiUnavailable };
  }
  if (typeof detail === 'string') {
    return { message: detail, aiUnavailable };
  }
  if (detail?.message) {
    return { message: detail.message, aiUnavailable };
  }
  return { message: fallback, aiUnavailable };
}
