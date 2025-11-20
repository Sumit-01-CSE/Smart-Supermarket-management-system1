const RAW_BACKEND_URL = process.env.REACT_APP_BACKEND_URL || 'http://localhost:8000';
const BACKEND_URL = RAW_BACKEND_URL.replace(/\/$/, '');

export const API_URL = `${BACKEND_URL}/api`;

