This is a [Next.js](https://nextjs.org/) project bootstrapped with [`create-next-app`](https://github.com/vercel/next.js/tree/canary/packages/create-next-app).

## Getting Started

### Prerequisites

1. **Install Node.js and pnpm**
   
   This project uses [pnpm](https://pnpm.io/) as the package manager. If you don't have pnpm installed, you can install it using one of the following methods:

   ```bash
   # Using npm
   npm install -g pnpm

   # Using Homebrew (macOS)
   brew install pnpm

   # Using curl (Linux/macOS)
   curl -fsSL https://get.pnpm.io/install.sh | sh -
   ```

2. **Environment Setup**

   Create a `.env.local` file in the client directory with the following variables:

   ```bash
   # Authentication
   AUTH_SECRET=your_authentication_secret
   NEXTAUTH_URL=http://localhost:3000

   # API and WebSocket endpoints
   NEXT_PUBLIC_API_URL=http://localhost:8000
   NEXT_PUBLIC_WEBSOCKET_URL=ws://localhost:8765

   # Optional upload limits
   NEXT_PUBLIC_MAX_UPLOAD_ROWS=5000
   NEXT_PUBLIC_MIN_UPLOAD_ROWS=75
   ```

3. **Install Dependencies**

   ```bash
   pnpm install
   ```

### Development Server

Run the development server:

```bash
pnpm dev
```
