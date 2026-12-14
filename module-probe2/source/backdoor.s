@ svcCustomBackdoor stub -- Luma custom SVC 0x80.
@ Convention (Rosalina csvc.s / k11_extension CustomBackdoor.s):
@   svcCustomBackdoor(func, arg, ...) -- the kernel handler moves
@   r0<-r1, r1<-r2, r2<-r3 and calls func, so the kernel-side
@   function receives (arg, ...). Only the APP vehicle calls this;
@   the CXI vehicle links it but never calls it (V9 is app-only).
.arm
.balign 4
.section .text.svcCustomBackdoor, "ax", %progbits
.global svcCustomBackdoor
.type svcCustomBackdoor, %function
.align 2
svcCustomBackdoor:
	svc 0x80
	bx lr
