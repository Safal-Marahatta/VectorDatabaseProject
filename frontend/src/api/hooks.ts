import { useMutation, useQuery } from '@tanstack/react-query';

import { apiRequest } from './client';
import type { components } from './types';

export type HealthResponse = components['schemas']['HealthResponse'];
export type SearchResult = components['schemas']['SearchResult'];

export function useSearchCats() {
  return useMutation({
    mutationFn: (photos: File[]) => {
      const body = new FormData();
      photos.forEach((photo) => body.append('images', photo));
      return apiRequest<SearchResult[]>('/api/search', { method: 'POST', body });
    },
  });
}

const HEALTH_POLL_MS = 15_000;

export function useHealth() {
  return useQuery({
    queryKey: ['health'],
    queryFn: () => apiRequest<HealthResponse>('/api/health'),
    refetchInterval: HEALTH_POLL_MS,
    retry: false,
  });
}
