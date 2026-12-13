export const InterviewDifficulty = {
  EASY: 'EASY',
  MEDIUM: 'MEDIUM',
  HARD: 'HARD',
} as const;

export type InterviewDifficulty = (typeof InterviewDifficulty)[keyof typeof InterviewDifficulty];

export const InterviewStatus = {
  CREATED: 'CREATED',
  PARSING: 'PARSING',
  READY: 'READY',
  IN_PROGRESS: 'IN_PROGRESS',
  COMPLETED: 'COMPLETED',
  FAILED: 'FAILED',
} as const;

export type InterviewStatus = (typeof InterviewStatus)[keyof typeof InterviewStatus];

export type InterviewPhase = 'idle' | 'speaking' | 'listening' | 'thinking';

// ── Request Types ──

export interface InterviewSessionCreate {
  organization_id?: string;
  planned_duration_minutes: number;
  difficulty: InterviewDifficulty;
}

export interface SubmitAnswerRequest {
  answer: string;
}

// ── Response Types ──

export interface InterviewSessionResponse {
  id: string;
  status: InterviewStatus;
  difficulty: InterviewDifficulty;
  planned_duration_minutes: number;
  created_at: string;
}

export interface ResumeResponse {
  id: string;
  interview_session_id: string;
  original_filename: string;
  storage_path: string;
  storage_provider: string;
  mime_type: string;
  file_size: number;
}

export interface JobDescriptionResponse {
  id: string;
  interview_session_id: string;
  original_filename: string;
  storage_path: string;
  mime_type: string;
  file_size: number;
  raw_text: string | null;
}

export interface QuestionResponse {
  question_id: string;
  runtime_version: number;
  deadline_at: string | null;
  managed_speech: boolean;
  managed_tts: boolean;
  turn_number: number;
  section_title: string;
  question: string;
  question_type: 'MAIN' | 'FOLLOW_UP';
  main_question_number: number;
  main_questions_completed: number;
  total_main_questions: number;
  action: 'START' | 'PROBE' | 'CLARIFY' | 'ADVANCE';
  interviewer_message: string;
  sections?: [category: string, completed: number, total: number][];
  section_category?: string | null;
}

export interface VoiceMetrics {
  first_partial_ms?: number;
  first_final_ms?: number;
  first_audible_ms?: number;
  turn_to_audio_ms?: number;
}

export interface AnswerSubmissionRequest {
  answer: string;
  question_id: string;
  submission_id: string;
  runtime_version: number;
  input_mode: 'typed' | 'browser' | 'sarvam';
  voice_metrics?: VoiceMetrics;
}

export interface ReportFinding {
    turn_id: string;
    turn_number: number;
    question: string;
    criterion_id: string;
    criterion: string;
    kind: 'strength' | 'practice';
    awarded_score: number;
    maximum_score: number;
    spans: { start: number; end: number; quote: string }[];
    practice: string;
    observation?: string | null;
    why_it_matters?: string | null;
}

export interface InterviewReport {
  findings?: ReportFinding[];
  question_feedback?: { turn_number: number; question: string; judgments: ReportFinding[] }[];
  evidence_coverage?: { verified: number; total: number } | null;
  overall_score: number | null;
  technical_score: number | null;
  communication_score: number | null;
  strengths: string[];
  areas_for_improvement: string[];
  summary: string;
  recommendation: string;
  rubric_version?: string | null;
  total_awarded_score?: number | null;
  total_maximum_score?: number | null;
  question_count?: number | null;
  report_status?: 'PENDING' | 'PROCESSING' | 'COMPLETED' | 'PARTIAL' | 'FAILED';
  evaluation_status?: 'PENDING' | 'COMPLETE' | 'PARTIAL';
  evaluated_answer_count?: number | null;
  failed_answer_count?: number | null;
  unverified_evidence_count?: number | null;
  narrative_source?: 'MODEL' | 'DETERMINISTIC_FALLBACK' | 'VERIFIED_RUBRIC';
}

export interface InterviewSessionHistoryItem {
  id: string;
  status: InterviewStatus;
  difficulty: InterviewDifficulty;
  planned_duration_minutes: number;
  created_at: string;
  completed_at: string | null;
  turn_count: number;
  report_preview: InterviewReportPreview | null;
}

export interface InterviewReportPreview {
  overall_score: number | null;
  summary: string;
  recommendation: string;
  rubric_version: string | null;
}

export interface InterviewHistoryReport extends Omit<InterviewReport, 'overall_score' | 'technical_score' | 'communication_score'> {
  overall_score: number | null;
  technical_score: number | null;
  communication_score: number | null;
}

export interface InterviewSessionHistoryPage {
  items: InterviewSessionHistoryItem[];
  next_cursor: string | null;
}

export interface InterviewSessionHistoryDetail extends Omit<InterviewSessionHistoryItem, 'report_preview'> {
  report: InterviewHistoryReport | null;
}

export interface AnswerEvaluation {
  rubric_version: string | null;
  awarded_score: number | null;
  maximum_score: number | null;
  score: number | null;
  score_percentage: number | null;
  technical_score: number | null;
  communication_score: number | null;
  technical_percentage: number | null;
  communication_percentage: number | null;
  criteria: {
    criterion_id: 'ACCURACY' | 'COVERAGE' | 'REASONING' | 'COMMUNICATION';
    criterion: string;
    description: string;
    maximum_score: number;
    awarded_score: number | null;
    evidence: string;
    evidence_verified?: boolean;
  }[];
  feedback: string;
  strengths: string[];
  weaknesses: string[];
  missing_topics: string[];
  suggested_improvement: string;
}

export interface ConversationTurnHistory {
  id: string;
  interview_session_id: string;
  turn_number: number;
  created_at: string;
  completed_at: string | null;
  section_title: string;
  question: string;
  question_type: 'MAIN' | 'FOLLOW_UP';
  candidate_answer: string;
  evaluation: AnswerEvaluation | null;
}

export interface SubmitAnswerResponse {
  interview_completed: boolean;
  current_question: QuestionResponse | null;
  report: InterviewReport | null;
  action: 'PROBE' | 'CLARIFY' | 'ADVANCE' | 'END' | null;
}

export interface StartPreparationResponse {
  Message: string;
}
