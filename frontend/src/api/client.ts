import type { components } from './types';

type ErrorResponse = components['schemas']['ErrorResponse'];

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

async function toApiError(response: Response): Promise<ApiError> {
  try {
    const body = (await response.json()) as ErrorResponse;
    return new ApiError(response.status, body.error.code, body.error.message);
  } catch {
    // For example the dev proxy answering with an empty 500 while the API is down.
    return new ApiError(
      response.status,
      'unexpected_response',
      `Request failed with status ${response.status}`,
    );
  }
}

export async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) {
    throw await toApiError(response);
  }
  return (await response.json()) as T;
}
