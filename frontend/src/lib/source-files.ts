export const sourcePath=(file:File)=>file.webkitRelativePath||file.name
export function isSystemFile(path:string){
  return path.replaceAll('\\','/').split('/').some(part=>part.startsWith('._')||['__macosx','.ds_store','thumbs.db','desktop.ini','$recycle.bin','system volume information'].includes(part.toLowerCase()))
}
