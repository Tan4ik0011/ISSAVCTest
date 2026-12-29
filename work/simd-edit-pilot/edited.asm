
edited.o:     file format elf64-x86-64


Disassembly of section .text:

0000000000000000 <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)>:
   0:	55                   	push   %rbp
   1:	41 57                	push   %r15
   3:	41 56                	push   %r14
   5:	41 55                	push   %r13
   7:	41 54                	push   %r12
   9:	53                   	push   %rbx
   a:	48 83 ec 18          	sub    $0x18,%rsp
   e:	48 89 4c 24 08       	mov    %rcx,0x8(%rsp)
  13:	48 89 34 24          	mov    %rsi,(%rsp)
  17:	48 8b 44 24 50       	mov    0x50(%rsp),%rax
  1c:	48 c7 00 00 00 00 00 	movq   $0x0,(%rax)
  23:	4c 89 4c 24 10       	mov    %r9,0x10(%rsp)
  28:	4d 85 c9             	test   %r9,%r9
  2b:	74 5e                	je     8b <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)+0x8b>
  2d:	4d 89 c4             	mov    %r8,%r12
  30:	4d 85 c0             	test   %r8,%r8
  33:	74 56                	je     8b <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)+0x8b>
  35:	48 89 d3             	mov    %rdx,%rbx
  38:	48 89 fd             	mov    %rdi,%rbp
  3b:	45 31 ff             	xor    %r15d,%r15d
  3e:	66 90                	xchg   %ax,%ax
  40:	45 31 f6             	xor    %r14d,%r14d
  43:	45 31 ed             	xor    %r13d,%r13d
  46:	66 2e 0f 1f 84 00 00 	cs nopw 0x0(%rax,%rax,1)
  4d:	00 00 00 
  50:	42 0f b6 7c 35 00    	movzbl 0x0(%rbp,%r14,1),%edi
  56:	42 0f b6 34 33       	movzbl (%rbx,%r14,1),%esi
  5b:	e8 00 00 00 00       	call   60 <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)+0x60>
			5c: R_X86_64_PLT32	Simd::Base::PixelDifference(int, int)-0x4
  60:	41 01 c5             	add    %eax,%r13d
  63:	49 83 c6 01          	add    $0x1,%r14
  67:	4d 39 f4             	cmp    %r14,%r12
  6a:	75 e4                	jne    50 <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)+0x50>
  6c:	49 63 c5             	movslq %r13d,%rax
  6f:	48 8b 4c 24 50       	mov    0x50(%rsp),%rcx
  74:	48 01 01             	add    %rax,(%rcx)
  77:	48 03 2c 24          	add    (%rsp),%rbp
  7b:	48 03 5c 24 08       	add    0x8(%rsp),%rbx
  80:	49 83 c7 01          	add    $0x1,%r15
  84:	4c 3b 7c 24 10       	cmp    0x10(%rsp),%r15
  89:	75 b5                	jne    40 <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)+0x40>
  8b:	48 83 c4 18          	add    $0x18,%rsp
  8f:	5b                   	pop    %rbx
  90:	41 5c                	pop    %r12
  92:	41 5d                	pop    %r13
  94:	41 5e                	pop    %r14
  96:	41 5f                	pop    %r15
  98:	5d                   	pop    %rbp
  99:	c3                   	ret
