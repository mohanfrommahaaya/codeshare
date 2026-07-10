import { NextAuthOptions } from 'next-auth';
import AzureADProvider from 'next-auth/providers/azure-ad';
import prisma from '@/lib/db';

export const authOptions: NextAuthOptions = {
  // Use JWT strategy - more reliable behind Azure App Service reverse proxy
  // No Prisma adapter needed for JWT sessions; we manage users manually
  providers: [
    AzureADProvider({
      clientId: process.env.AZURE_AD_CLIENT_ID!,
      clientSecret: process.env.AZURE_AD_CLIENT_SECRET!,
      tenantId: process.env.AZURE_AD_TENANT_ID!,
      authorization: {
        params: {
          scope: 'openid profile email User.Read',
        },
      },
    }),
  ],
  callbacks: {
    async signIn({ user, account, profile }) {
      if (!user.email) return false;

      // Find or create user in DB
      let dbUser = await prisma.user.findUnique({
        where: { email: user.email },
      });

      // Auto-authorize users from the mahaaya.com tenant
      const isTenantUser = user.email.endsWith('@mahaaya.com');

      if (!dbUser) {
        dbUser = await prisma.user.create({
          data: {
            email: user.email,
            name: user.name || (profile as any)?.name || null,
            image: user.image || null,
            isAuthorized: isTenantUser,
            role: isTenantUser ? 'ADMIN' : 'USER',
          },
        });
      } else {
        // Update name/image and auto-authorize tenant users if not already
        const updates: any = {};
        if (!dbUser.name && user.name) updates.name = user.name;
        if (!dbUser.image && user.image) updates.image = user.image;
        if (isTenantUser && !dbUser.isAuthorized) updates.isAuthorized = true;
        if (Object.keys(updates).length > 0) {
          await prisma.user.update({ where: { id: dbUser.id }, data: updates });
          if (updates.isAuthorized) dbUser.isAuthorized = true;
        }
      }

      // Audit log
      await prisma.auditLog.create({
        data: {
          userId: dbUser.id,
          action: 'SIGN_IN',
          entity: 'User',
          entityId: dbUser.id,
        },
      }).catch(() => {});

      return true;
    },
    async jwt({ token, user, account, profile }) {
      if (user?.email) {
        // First sign-in - enrich the JWT with DB info
        const dbUser = await prisma.user.findUnique({
          where: { email: user.email },
          select: { id: true, role: true, isAuthorized: true },
        });

        if (dbUser) {
          token.id = dbUser.id;
          token.role = dbUser.role;
          token.isAuthorized = dbUser.isAuthorized;
        }
      }
      return token;
    },
    async session({ session, token }) {
      if (session.user && token) {
        session.user.id = (token.id as string) ?? '';
        session.user.role = (token.role as any) ?? 'USER';
        session.user.isAuthorized = (token.isAuthorized as boolean) ?? false;
      }
      return session;
    },
    async redirect({ url, baseUrl }) {
      if (url.startsWith('/')) return `${baseUrl}${url}`;
      if (new URL(url).origin === baseUrl) return url;
      return baseUrl;
    },
  },
  pages: {
    signIn: '/auth/signin',
    error: '/auth/signin',
  },
  session: {
    strategy: 'jwt',
    maxAge: 8 * 60 * 60, // 8 hours
  },
  events: {
    async signOut({ token }) {
      if (token?.id) {
        await prisma.auditLog.create({
          data: {
            userId: token.id as string,
            action: 'SIGN_OUT',
            entity: 'User',
            entityId: token.id as string,
          },
        }).catch(() => {});
      }
    },
  },
};
