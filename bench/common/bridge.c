/* Thin shared SQL bridge: three runners issue the same prepared SQL on the same
 * system SQLite via this ABI. No language-specific SQL optimization is hidden.
 * Public SQLite API signatures follow the SQLite C interface. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
typedef struct sqlite3 sqlite3;
typedef struct sqlite3_stmt sqlite3_stmt;
typedef void(*dtor)(void*);
extern int sqlite3_open(const char*,sqlite3**),sqlite3_close(sqlite3*);
extern int sqlite3_exec(sqlite3*,const char*,void*,void*,char**);
extern int sqlite3_prepare_v2(sqlite3*,const char*,int,sqlite3_stmt**,const char**);
extern int sqlite3_bind_text(sqlite3_stmt*,int,const char*,int,dtor),sqlite3_bind_int(sqlite3_stmt*,int,int);
extern int sqlite3_step(sqlite3_stmt*),sqlite3_finalize(sqlite3_stmt*),sqlite3_reset(sqlite3_stmt*);
extern int sqlite3_column_int(sqlite3_stmt*,int);
extern const char*sqlite3_libversion(void),*sqlite3_errmsg(sqlite3*);
const char*mb_sqlite_version(void){return sqlite3_libversion();}
typedef struct { sqlite3*d;sqlite3_stmt*search,*up; } DB;
static void check(DB*b,int code,int want){if(code!=want){fprintf(stderr,"SQLite %d wanted %d: %s\n",code,want,b?sqlite3_errmsg(b->d):"");exit(11);}}
static void ex(DB*b,const char*s){check(b,sqlite3_exec(b->d,s,NULL,NULL,NULL),0);}
void*mb_open(const char*path,const char*query){DB*b=(DB*)calloc(1,sizeof(DB));if(!b)exit(12);
check(b,sqlite3_open(path,&b->d),0);ex(b,"PRAGMA journal_mode=WAL;PRAGMA synchronous=FULL;PRAGMA cache_size=-8192;PRAGMA busy_timeout=2000");
check(b,sqlite3_prepare_v2(b->d,query,-1,&b->search,NULL),0);check(b,sqlite3_prepare_v2(b->d,"INSERT OR IGNORE INTO imported VALUES(?1)",-1,&b->up,NULL),0);return b;}
int64_t mb_search(void*handle,int q){DB*b=handle;char term[50];snprintf(term,sizeof(term),"artist:band%d",q%193);sqlite3_stmt*s=b->search;
check(b,sqlite3_bind_text(s,1,term,-1,(dtor)(intptr_t)-1),0);check(b,sqlite3_bind_int(s,2,30000+(q*71)%90000),0);check(b,sqlite3_bind_int(s,3,(q%3)*10),0);
int n=0,r;int64_t val=0;while((r=sqlite3_step(s))==100){val+=(int64_t)(++n)*sqlite3_column_int(s,0);}check(b,r,101);check(b,sqlite3_reset(s),0);return val;}
void mb_begin(void*handle){ex(handle,"BEGIN IMMEDIATE");} void mb_commit(void*handle){ex(handle,"COMMIT");}
void mb_insert(void*handle,const char*k){DB*b=handle;check(b,sqlite3_bind_text(b->up,1,k,-1,(dtor)(intptr_t)-1),0);check(b,sqlite3_step(b->up),101);check(b,sqlite3_reset(b->up),0);}
int mb_count(void*handle){DB*b=handle;sqlite3_stmt*s;check(b,sqlite3_prepare_v2(b->d,"SELECT count(*) FROM imported",-1,&s,NULL),0);check(b,sqlite3_step(s),100);int n=sqlite3_column_int(s,0);check(b,sqlite3_finalize(s),0);return n;}
void mb_close(void*handle){DB*b=handle;check(b,sqlite3_finalize(b->search),0);check(b,sqlite3_finalize(b->up),0);check(b,sqlite3_close(b->d),0);free(b);}

/* Linux kernel memory counters for this actual runner after exec(), rather than
 * the inherited pre-exec high-water mark returned by wait4. */
long mb_mem_kib(int peak) {
  FILE *f=fopen("/proc/self/status","r");
  if(!f) return -1;
  char line[256]; long value=-1;
  while(fgets(line,sizeof(line),f)) {
    if(sscanf(line,peak?"VmHWM: %ld kB":"VmRSS: %ld kB",&value)==1) break;
  }
  fclose(f); return value;
}
