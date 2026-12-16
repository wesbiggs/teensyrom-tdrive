/* Built with -DTD_DEV0=10 -DTD_DEV1=11 to prove the compile-time device numbers take effect. */
#include "tdrive.h"   /* the tree's tdrive/ (Makefile: -I) */
#include <stdio.h>
#include <stdlib.h>
int main(void)
{
    static tdrive_t v;
    tdrive_init(&v);
    int ok = tdrive_unit_for(&v, 10) == 0 && tdrive_unit_for(&v, 11) == 1 &&
             tdrive_unit_for(&v, 8) == -1 && tdrive_unit_for(&v, 9) == -1;
    printf("%s compile-time TD_DEV0/TD_DEV1 = %d/%d\n", ok ? "PASS" : "FAIL", v.dev[0], v.dev[1]);
    return ok ? 0 : 1;
}
