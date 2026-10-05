/**
 * API Client Utility
 *
 * Provides a clean, typed interface for making API calls that works both
 * client-side and server-side. Built on the fetch API with proper error handling.
 */
import { BASE_URL } from '@/constants';

// Types
export interface ApiResponse<T = any> {
    data: T;
    status: number;
    statusText: string;
}

export interface ApiError extends Error {
    status?: number;
    statusText?: string;
    url?: string;
}

export interface RequestOptions extends Omit<RequestInit, 'body'> {
    params?: Record<string, string | number | boolean | string[] | number[]>;
    body?: any;
    baseURL?: string;
}

// Configuration
const DEFAULT_OPTIONS: RequestInit = {
    credentials: 'include' as RequestCredentials,
    cache: 'no-store' as RequestCache,
    headers: {
        'Content-Type': 'application/json',
    },
};

// Helper functions
function buildURL(
    path: string,
    params?: Record<string, string | number | boolean | string[] | number[]>,
    baseURL = BASE_URL
): string {
    // normalize both sides
    const normalizedBase = baseURL.replace(/\/+$/, '');
    const normalizedPath = path.replace(/^\/+/, '');
    const url = new URL(`${normalizedBase}/${normalizedPath}`);

    if (params) {
        Object.entries(params).forEach(([key, value]) => {
            if (value !== undefined && value !== null) {
                if (Array.isArray(value)) {
                    value.forEach((item) =>
                        url.searchParams.append(key, String(item))
                    );
                } else {
                    url.searchParams.append(key, String(value));
                }
            }
        });
    }

    return url.toString();
}

function createApiError(
    response: Response,
    url: string,
    message?: string
): ApiError {
    const error = new Error(
        message || `API error (${response.status}): ${response.statusText}`
    ) as ApiError;
    error.status = response.status;
    error.statusText = response.statusText;
    error.url = url;
    return error;
}

// Core request function
async function request<T = any>(
    method: string,
    path: string,
    options: RequestOptions = {}
): Promise<T> {
    const { params, body, baseURL, headers, ...fetchOptions } = options;

    const url = buildURL(path, params, baseURL);

    // 🔎 ADD LOGGING HERE
    console.log(`[api.ts] ${method.toUpperCase()} →`, url, {
        params,
        baseURL: baseURL ?? BASE_URL,
    });


    const requestInit: RequestInit = {
        ...DEFAULT_OPTIONS,
        ...fetchOptions,
        method: method.toUpperCase(),
        headers: {
            ...DEFAULT_OPTIONS.headers,
            ...headers,
        },
    };

    // Add body for methods that support it
    if (body && ['POST', 'PUT', 'PATCH'].includes(requestInit.method!)) {
        if (body instanceof FormData) {
            // Remove Content-Type header for FormData (browser will set it with boundary)
            delete (requestInit.headers as Record<string, string>)[
                'Content-Type'
            ];
            requestInit.body = body;
        } else {
            requestInit.body = JSON.stringify(body);
        }
    }

    try {
        const response = await fetch(url, requestInit);

        // Handle different response statuses
        if (!response.ok) {
            let errorMessage = `API error (${response.status}): ${response.statusText}`;

            try {
                const errorText = await response.text();
                if (errorText) {
                    errorMessage = `API error (${response.status}): ${errorText}`;
                }
            } catch {
                // If we can't read the error text, use the default message
            }

            throw createApiError(response, url, errorMessage);
        }

        // Handle 204 No Content
        if (response.status === 204) {
            return null as T;
        }

        // Handle empty responses
        const contentType = response.headers.get('content-type');
        if (!contentType?.includes('application/json')) {
            const text = await response.text();
            return text as T;
        }

        const data = await response.json();
        return data as T;
    } catch (error) {
        // Add context to the error
        if (error instanceof Error && !(error as ApiError).url) {
            (error as ApiError).url = url;
        }
        throw error;
    }
}

// HTTP method functions
const api = {
    /**
     * GET request
     */
    get: <T = any>(path: string, options?: Omit<RequestOptions, 'body'>) =>
        request<T>('GET', path, options),

    /**
     * POST request
     */
    post: <T = any>(path: string, body?: any, options?: RequestOptions) =>
        request<T>('POST', path, { ...options, body }),

    /**
     * PUT request
     */
    put: <T = any>(path: string, body?: any, options?: RequestOptions) =>
        request<T>('PUT', path, { ...options, body }),

    /**
     * PATCH request
     */
    patch: <T = any>(path: string, body?: any, options?: RequestOptions) =>
        request<T>('PATCH', path, { ...options, body }),

    /**
     * DELETE request
     */
    delete: <T = any>(path: string, options?: Omit<RequestOptions, 'body'>) =>
        request<T>('DELETE', path, options),

    /**
     * Custom request with full control
     */
    request,

    /**
     * Create a new API instance with a different base URL
     */
    create: (baseURL: string) => ({
        get: <T = any>(path: string, options?: Omit<RequestOptions, 'body'>) =>
            request<T>('GET', path, { ...options, baseURL }),
        post: <T = any>(path: string, body?: any, options?: RequestOptions) =>
            request<T>('POST', path, { ...options, body, baseURL }),
        put: <T = any>(path: string, body?: any, options?: RequestOptions) =>
            request<T>('PUT', path, { ...options, body, baseURL }),
        patch: <T = any>(path: string, body?: any, options?: RequestOptions) =>
            request<T>('PATCH', path, { ...options, body, baseURL }),
        delete: <T = any>(
            path: string,
            options?: Omit<RequestOptions, 'body'>
        ) => request<T>('DELETE', path, { ...options, baseURL }),
        request: (method: string, path: string, options?: RequestOptions) =>
            request(method, path, { ...options, baseURL }),
    }),
};

export default api;
