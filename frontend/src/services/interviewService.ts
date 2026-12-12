import api from './api';
import type {
  InterviewSessionCreate,
  InterviewSessionResponse,
  QuestionResponse,
  SubmitAnswerResponse,
  StartPreparationResponse,
  InterviewSessionHistoryDetail,
  InterviewReport,
  AnswerSubmissionRequest,
} from '../types/interview';

type InterviewCompletion = {
  report: 'none' | 'preparing' | 'ready' | 'failed';
  email: 'pending' | 'sent' | 'failed' | 'unavailable';
  feedback_submitted: boolean;
};

export const interviewService = {
  submitSupportIssue: async (sessionId: string, data: FormData) =>
    (await api.post<{ reference: string }>(`/interview-sessions/${sessionId}/support`, data)).data,

  getCompletion: async (sessionId: string): Promise<InterviewCompletion> =>
    (await api.get<InterviewCompletion>(`/interview-sessions/${sessionId}/completion`)).data,

  sendFeedback: async (sessionId: string, feedback: { rating?: number; comments: string }): Promise<void> => {
    await api.put(`/interview-sessions/${sessionId}/feedback`, feedback);
  },

  getReport: async (sessionId: string, signal?: AbortSignal): Promise<InterviewReport | null> => {
    const response = await api.get<InterviewReport | null>(`/interview-sessions/${sessionId}/report`, { signal });
    return response.data;
  },
  createSession: async (data: InterviewSessionCreate): Promise<InterviewSessionResponse> => {
    const response = await api.post<InterviewSessionResponse>('/interview-sessions/', data);
    return response.data;
  },

  startPreparation: async (sessionId: string): Promise<StartPreparationResponse> => {
    const response = await api.post<StartPreparationResponse>(
      `/interview-sessions/${sessionId}/start`
    );
    return response.data;
  },

  beginInterview: async (sessionId: string): Promise<QuestionResponse> => {
    const response = await api.post<QuestionResponse>(
      `/interview-sessions/${sessionId}/begin`
    );
    return response.data;
  },

  submitAnswer: async (sessionId: string, submission: AnswerSubmissionRequest): Promise<SubmitAnswerResponse> => {
    const response = await api.post<SubmitAnswerResponse>(
      `/interview-sessions/${sessionId}/answer`,
      submission,
      {
        headers: {
          'Content-Type': 'application/json',
        },
      }
    );
    return response.data;
  },

  finish: async (sessionId: string): Promise<void> => {
    await api.post(`/interview-sessions/${sessionId}/finish`);
  },

  getSessionDetail: async (sessionId: string): Promise<InterviewSessionHistoryDetail> => {
    const response = await api.get<InterviewSessionHistoryDetail>(
      `/interview-sessions/${sessionId}`
    );
    return response.data;
  },
};
