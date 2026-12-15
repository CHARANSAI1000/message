import type { User } from '../../../shared/types';
import { request } from '../../../shared/api/client';

export const usersApi = {
  lookup: (username: string) => request<User>('GET', `/api/v1/users/lookup?username=${encodeURIComponent(username)}`),
  get: (id: string) => request<User>('GET', `/api/v1/users/${id}`),
};
