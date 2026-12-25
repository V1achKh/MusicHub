#include <stdint.h>
void*mb_open(const char*,const char*);
const char*mb_sqlite_version(void);
int64_t mb_search(void*,int);
void mb_begin(void*);void mb_commit(void*);void mb_insert(void*,const char*);
int mb_count(void*);void mb_close(void*);

long mb_mem_kib(int);
