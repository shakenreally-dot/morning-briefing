const wordmarkUrl = new URL('./shakenbench-wordmark.png', import.meta.url).href;

export function WorkbenchWordmark() {
  return <img className="workbench-wordmark" src={wordmarkUrl} width={2172} height={724} alt="" />;
}
