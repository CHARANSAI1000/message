import type { PublicKey } from '../../../shared/types';
import { request } from '../../../shared/api/client';

export const keysApi = {
  upload: (spki: string) => request<PublicKey>('POST', '/api/v1/keys', { spki }),
  get: (keyId: number) => request<PublicKey>('GET', `/api/v1/keys/${keyId}`),
};
