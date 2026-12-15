/** @type {import('next').NextConfig} */
const nextConfig = {
  // The local preview can use either hostname; Next dev otherwise rejects
  // its own JavaScript chunks when the two names are mixed.
  allowedDevOrigins: ["localhost", "127.0.0.1"],
};

export default nextConfig;
