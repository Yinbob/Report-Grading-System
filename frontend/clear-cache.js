#!/usr/bin/env node
/**
 * 清除Vite开发服务器缓存的脚本
 * 注意：由于package.json设置了"type": "module"，需要使用.mjs扩展名或使用import
 */
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const cacheDirs = [
  path.join(__dirname, 'node_modules', '.vite'),
  path.join(__dirname, 'dist'),
];

console.log('正在清除Vite缓存...\n');

cacheDirs.forEach(dir => {
  if (fs.existsSync(dir)) {
    try {
      fs.rmSync(dir, { recursive: true, force: true });
      console.log(`✅ 已删除: ${dir}`);
    } catch (error) {
      console.error(`❌ 删除失败: ${dir}`, error.message);
    }
  } else {
    console.log(`⏭️  跳过（不存在）: ${dir}`);
  }
});

console.log('\n缓存清除完成！请重新运行 npm run dev');

