/** CSRF 값은 메모리에만 보관하고 인증 쿠키는 브라우저가 관리한다. */
export const AUTH_EXPIRED_EVENT = "kavad:auth-expired";
let csrfToken: string | null = null;
export const setCsrfToken = (value: string | null) => { csrfToken = value; };
export const getCsrfToken = () => csrfToken;
