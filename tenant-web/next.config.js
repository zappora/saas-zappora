/** @type {import('next').NextConfig} */
// trailingSlash emits /book/index.html etc., so deep links work on static hosting without rewrites.
module.exports = { output: "export", trailingSlash: true, images: { unoptimized: true } };
