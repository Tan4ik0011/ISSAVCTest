; ModuleID = '/workspace/eval/expression_study/results_integer_reduction_rev5/miniAero_setupCommunication_independent_integer_reductions/candidate/kernel.cpp'
source_filename = "/workspace/eval/expression_study/results_integer_reduction_rev5/miniAero_setupCommunication_independent_integer_reductions/candidate/kernel.cpp"
target datalayout = "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-f80:128-n8:16:32:64-S128"
target triple = "x86_64-pc-linux-gnu"

@num_procs_ = dso_local local_unnamed_addr global i32 0, align 4
@recvCount = dso_local local_unnamed_addr global i32* null, align 8
@sendCount = dso_local local_unnamed_addr global i32* null, align 8

; Function Attrs: mustprogress nofree norecurse nosync nounwind uwtable
define dso_local void @_Z6kernelPi(i32* nocapture noundef writeonly %0) local_unnamed_addr #0 !dbg !9 {
  %2 = load i32, i32* @num_procs_, align 4, !tbaa !13
  %3 = icmp sgt i32 %2, 0, !dbg !17
  br i1 %3, label %4, label %208, !dbg !18

4:                                                ; preds = %1
  %5 = load i32*, i32** @recvCount, align 8, !tbaa !19
  %6 = zext i32 %2 to i64, !dbg !17
  %7 = icmp ult i32 %2, 32, !dbg !18
  br i1 %7, label %98, label %8, !dbg !18

8:                                                ; preds = %4
  %9 = and i64 %6, 4294967264, !dbg !18
  %10 = add nsw i64 %9, -32, !dbg !18
  %11 = lshr exact i64 %10, 5, !dbg !18
  %12 = add nuw nsw i64 %11, 1, !dbg !18
  %13 = and i64 %12, 1, !dbg !18
  %14 = icmp eq i64 %10, 0, !dbg !18
  br i1 %14, label %60, label %15, !dbg !18

15:                                               ; preds = %8
  %16 = and i64 %12, 1152921504606846974, !dbg !18
  br label %17, !dbg !18

17:                                               ; preds = %17, %15
  %18 = phi i64 [ 0, %15 ], [ %57, %17 ], !dbg !21
  %19 = phi <8 x i32> [ zeroinitializer, %15 ], [ %53, %17 ]
  %20 = phi <8 x i32> [ zeroinitializer, %15 ], [ %54, %17 ]
  %21 = phi <8 x i32> [ zeroinitializer, %15 ], [ %55, %17 ]
  %22 = phi <8 x i32> [ zeroinitializer, %15 ], [ %56, %17 ]
  %23 = phi i64 [ 0, %15 ], [ %58, %17 ]
  %24 = getelementptr inbounds i32, i32* %5, i64 %18, !dbg !21
  %25 = bitcast i32* %24 to <8 x i32>*, !dbg !22
  %26 = load <8 x i32>, <8 x i32>* %25, align 4, !dbg !22, !tbaa !13
  %27 = getelementptr inbounds i32, i32* %24, i64 8, !dbg !22
  %28 = bitcast i32* %27 to <8 x i32>*, !dbg !22
  %29 = load <8 x i32>, <8 x i32>* %28, align 4, !dbg !22, !tbaa !13
  %30 = getelementptr inbounds i32, i32* %24, i64 16, !dbg !22
  %31 = bitcast i32* %30 to <8 x i32>*, !dbg !22
  %32 = load <8 x i32>, <8 x i32>* %31, align 4, !dbg !22, !tbaa !13
  %33 = getelementptr inbounds i32, i32* %24, i64 24, !dbg !22
  %34 = bitcast i32* %33 to <8 x i32>*, !dbg !22
  %35 = load <8 x i32>, <8 x i32>* %34, align 4, !dbg !22, !tbaa !13
  %36 = add <8 x i32> %26, %19, !dbg !23
  %37 = add <8 x i32> %29, %20, !dbg !23
  %38 = add <8 x i32> %32, %21, !dbg !23
  %39 = add <8 x i32> %35, %22, !dbg !23
  %40 = or i64 %18, 32, !dbg !21
  %41 = getelementptr inbounds i32, i32* %5, i64 %40, !dbg !21
  %42 = bitcast i32* %41 to <8 x i32>*, !dbg !22
  %43 = load <8 x i32>, <8 x i32>* %42, align 4, !dbg !22, !tbaa !13
  %44 = getelementptr inbounds i32, i32* %41, i64 8, !dbg !22
  %45 = bitcast i32* %44 to <8 x i32>*, !dbg !22
  %46 = load <8 x i32>, <8 x i32>* %45, align 4, !dbg !22, !tbaa !13
  %47 = getelementptr inbounds i32, i32* %41, i64 16, !dbg !22
  %48 = bitcast i32* %47 to <8 x i32>*, !dbg !22
  %49 = load <8 x i32>, <8 x i32>* %48, align 4, !dbg !22, !tbaa !13
  %50 = getelementptr inbounds i32, i32* %41, i64 24, !dbg !22
  %51 = bitcast i32* %50 to <8 x i32>*, !dbg !22
  %52 = load <8 x i32>, <8 x i32>* %51, align 4, !dbg !22, !tbaa !13
  %53 = add <8 x i32> %43, %36, !dbg !23
  %54 = add <8 x i32> %46, %37, !dbg !23
  %55 = add <8 x i32> %49, %38, !dbg !23
  %56 = add <8 x i32> %52, %39, !dbg !23
  %57 = add nuw i64 %18, 64, !dbg !21
  %58 = add i64 %23, 2, !dbg !21
  %59 = icmp eq i64 %58, %16, !dbg !21
  br i1 %59, label %60, label %17, !dbg !21, !llvm.loop !24

60:                                               ; preds = %17, %8
  %61 = phi <8 x i32> [ undef, %8 ], [ %53, %17 ]
  %62 = phi <8 x i32> [ undef, %8 ], [ %54, %17 ]
  %63 = phi <8 x i32> [ undef, %8 ], [ %55, %17 ]
  %64 = phi <8 x i32> [ undef, %8 ], [ %56, %17 ]
  %65 = phi i64 [ 0, %8 ], [ %57, %17 ]
  %66 = phi <8 x i32> [ zeroinitializer, %8 ], [ %53, %17 ]
  %67 = phi <8 x i32> [ zeroinitializer, %8 ], [ %54, %17 ]
  %68 = phi <8 x i32> [ zeroinitializer, %8 ], [ %55, %17 ]
  %69 = phi <8 x i32> [ zeroinitializer, %8 ], [ %56, %17 ]
  %70 = icmp eq i64 %13, 0, !dbg !21
  br i1 %70, label %88, label %71, !dbg !21

71:                                               ; preds = %60
  %72 = getelementptr inbounds i32, i32* %5, i64 %65, !dbg !21
  %73 = bitcast i32* %72 to <8 x i32>*, !dbg !22
  %74 = load <8 x i32>, <8 x i32>* %73, align 4, !dbg !22, !tbaa !13
  %75 = getelementptr inbounds i32, i32* %72, i64 8, !dbg !22
  %76 = bitcast i32* %75 to <8 x i32>*, !dbg !22
  %77 = load <8 x i32>, <8 x i32>* %76, align 4, !dbg !22, !tbaa !13
  %78 = getelementptr inbounds i32, i32* %72, i64 16, !dbg !22
  %79 = bitcast i32* %78 to <8 x i32>*, !dbg !22
  %80 = load <8 x i32>, <8 x i32>* %79, align 4, !dbg !22, !tbaa !13
  %81 = getelementptr inbounds i32, i32* %72, i64 24, !dbg !22
  %82 = bitcast i32* %81 to <8 x i32>*, !dbg !22
  %83 = load <8 x i32>, <8 x i32>* %82, align 4, !dbg !22, !tbaa !13
  %84 = add <8 x i32> %74, %66, !dbg !23
  %85 = add <8 x i32> %77, %67, !dbg !23
  %86 = add <8 x i32> %80, %68, !dbg !23
  %87 = add <8 x i32> %83, %69, !dbg !23
  br label %88, !dbg !18

88:                                               ; preds = %60, %71
  %89 = phi <8 x i32> [ %61, %60 ], [ %84, %71 ], !dbg !23
  %90 = phi <8 x i32> [ %62, %60 ], [ %85, %71 ], !dbg !23
  %91 = phi <8 x i32> [ %63, %60 ], [ %86, %71 ], !dbg !23
  %92 = phi <8 x i32> [ %64, %60 ], [ %87, %71 ], !dbg !23
  %93 = add <8 x i32> %90, %89, !dbg !18
  %94 = add <8 x i32> %91, %93, !dbg !18
  %95 = add <8 x i32> %92, %94, !dbg !18
  %96 = call i32 @llvm.vector.reduce.add.v8i32(<8 x i32> %95), !dbg !18
  %97 = icmp eq i64 %9, %6, !dbg !18
  br i1 %97, label %101, label %98, !dbg !18

98:                                               ; preds = %4, %88
  %99 = phi i64 [ 0, %4 ], [ %9, %88 ]
  %100 = phi i32 [ 0, %4 ], [ %96, %88 ]
  br label %200, !dbg !18

101:                                              ; preds = %200, %88
  %102 = phi i32 [ %96, %88 ], [ %205, %200 ], !dbg !23
  br i1 %3, label %103, label %208, !dbg !28

103:                                              ; preds = %101
  %104 = load i32*, i32** @sendCount, align 8, !tbaa !19
  %105 = zext i32 %2 to i64, !dbg !29
  %106 = icmp ult i32 %2, 32, !dbg !28
  br i1 %106, label %197, label %107, !dbg !28

107:                                              ; preds = %103
  %108 = and i64 %6, 4294967264, !dbg !28
  %109 = add nsw i64 %108, -32, !dbg !28
  %110 = lshr exact i64 %109, 5, !dbg !28
  %111 = add nuw nsw i64 %110, 1, !dbg !28
  %112 = and i64 %111, 1, !dbg !28
  %113 = icmp eq i64 %109, 0, !dbg !28
  br i1 %113, label %159, label %114, !dbg !28

114:                                              ; preds = %107
  %115 = and i64 %111, 1152921504606846974, !dbg !28
  br label %116, !dbg !28

116:                                              ; preds = %116, %114
  %117 = phi i64 [ 0, %114 ], [ %156, %116 ], !dbg !30
  %118 = phi <8 x i32> [ zeroinitializer, %114 ], [ %152, %116 ]
  %119 = phi <8 x i32> [ zeroinitializer, %114 ], [ %153, %116 ]
  %120 = phi <8 x i32> [ zeroinitializer, %114 ], [ %154, %116 ]
  %121 = phi <8 x i32> [ zeroinitializer, %114 ], [ %155, %116 ]
  %122 = phi i64 [ 0, %114 ], [ %157, %116 ]
  %123 = getelementptr inbounds i32, i32* %104, i64 %117, !dbg !30
  %124 = bitcast i32* %123 to <8 x i32>*, !dbg !31
  %125 = load <8 x i32>, <8 x i32>* %124, align 4, !dbg !31, !tbaa !13
  %126 = getelementptr inbounds i32, i32* %123, i64 8, !dbg !31
  %127 = bitcast i32* %126 to <8 x i32>*, !dbg !31
  %128 = load <8 x i32>, <8 x i32>* %127, align 4, !dbg !31, !tbaa !13
  %129 = getelementptr inbounds i32, i32* %123, i64 16, !dbg !31
  %130 = bitcast i32* %129 to <8 x i32>*, !dbg !31
  %131 = load <8 x i32>, <8 x i32>* %130, align 4, !dbg !31, !tbaa !13
  %132 = getelementptr inbounds i32, i32* %123, i64 24, !dbg !31
  %133 = bitcast i32* %132 to <8 x i32>*, !dbg !31
  %134 = load <8 x i32>, <8 x i32>* %133, align 4, !dbg !31, !tbaa !13
  %135 = add <8 x i32> %125, %118, !dbg !32
  %136 = add <8 x i32> %128, %119, !dbg !32
  %137 = add <8 x i32> %131, %120, !dbg !32
  %138 = add <8 x i32> %134, %121, !dbg !32
  %139 = or i64 %117, 32, !dbg !30
  %140 = getelementptr inbounds i32, i32* %104, i64 %139, !dbg !30
  %141 = bitcast i32* %140 to <8 x i32>*, !dbg !31
  %142 = load <8 x i32>, <8 x i32>* %141, align 4, !dbg !31, !tbaa !13
  %143 = getelementptr inbounds i32, i32* %140, i64 8, !dbg !31
  %144 = bitcast i32* %143 to <8 x i32>*, !dbg !31
  %145 = load <8 x i32>, <8 x i32>* %144, align 4, !dbg !31, !tbaa !13
  %146 = getelementptr inbounds i32, i32* %140, i64 16, !dbg !31
  %147 = bitcast i32* %146 to <8 x i32>*, !dbg !31
  %148 = load <8 x i32>, <8 x i32>* %147, align 4, !dbg !31, !tbaa !13
  %149 = getelementptr inbounds i32, i32* %140, i64 24, !dbg !31
  %150 = bitcast i32* %149 to <8 x i32>*, !dbg !31
  %151 = load <8 x i32>, <8 x i32>* %150, align 4, !dbg !31, !tbaa !13
  %152 = add <8 x i32> %142, %135, !dbg !32
  %153 = add <8 x i32> %145, %136, !dbg !32
  %154 = add <8 x i32> %148, %137, !dbg !32
  %155 = add <8 x i32> %151, %138, !dbg !32
  %156 = add nuw i64 %117, 64, !dbg !30
  %157 = add i64 %122, 2, !dbg !30
  %158 = icmp eq i64 %157, %115, !dbg !30
  br i1 %158, label %159, label %116, !dbg !30, !llvm.loop !33

159:                                              ; preds = %116, %107
  %160 = phi <8 x i32> [ undef, %107 ], [ %152, %116 ]
  %161 = phi <8 x i32> [ undef, %107 ], [ %153, %116 ]
  %162 = phi <8 x i32> [ undef, %107 ], [ %154, %116 ]
  %163 = phi <8 x i32> [ undef, %107 ], [ %155, %116 ]
  %164 = phi i64 [ 0, %107 ], [ %156, %116 ]
  %165 = phi <8 x i32> [ zeroinitializer, %107 ], [ %152, %116 ]
  %166 = phi <8 x i32> [ zeroinitializer, %107 ], [ %153, %116 ]
  %167 = phi <8 x i32> [ zeroinitializer, %107 ], [ %154, %116 ]
  %168 = phi <8 x i32> [ zeroinitializer, %107 ], [ %155, %116 ]
  %169 = icmp eq i64 %112, 0, !dbg !30
  br i1 %169, label %187, label %170, !dbg !30

170:                                              ; preds = %159
  %171 = getelementptr inbounds i32, i32* %104, i64 %164, !dbg !30
  %172 = bitcast i32* %171 to <8 x i32>*, !dbg !31
  %173 = load <8 x i32>, <8 x i32>* %172, align 4, !dbg !31, !tbaa !13
  %174 = getelementptr inbounds i32, i32* %171, i64 8, !dbg !31
  %175 = bitcast i32* %174 to <8 x i32>*, !dbg !31
  %176 = load <8 x i32>, <8 x i32>* %175, align 4, !dbg !31, !tbaa !13
  %177 = getelementptr inbounds i32, i32* %171, i64 16, !dbg !31
  %178 = bitcast i32* %177 to <8 x i32>*, !dbg !31
  %179 = load <8 x i32>, <8 x i32>* %178, align 4, !dbg !31, !tbaa !13
  %180 = getelementptr inbounds i32, i32* %171, i64 24, !dbg !31
  %181 = bitcast i32* %180 to <8 x i32>*, !dbg !31
  %182 = load <8 x i32>, <8 x i32>* %181, align 4, !dbg !31, !tbaa !13
  %183 = add <8 x i32> %173, %165, !dbg !32
  %184 = add <8 x i32> %176, %166, !dbg !32
  %185 = add <8 x i32> %179, %167, !dbg !32
  %186 = add <8 x i32> %182, %168, !dbg !32
  br label %187, !dbg !28

187:                                              ; preds = %159, %170
  %188 = phi <8 x i32> [ %160, %159 ], [ %183, %170 ], !dbg !32
  %189 = phi <8 x i32> [ %161, %159 ], [ %184, %170 ], !dbg !32
  %190 = phi <8 x i32> [ %162, %159 ], [ %185, %170 ], !dbg !32
  %191 = phi <8 x i32> [ %163, %159 ], [ %186, %170 ], !dbg !32
  %192 = add <8 x i32> %189, %188, !dbg !28
  %193 = add <8 x i32> %190, %192, !dbg !28
  %194 = add <8 x i32> %191, %193, !dbg !28
  %195 = call i32 @llvm.vector.reduce.add.v8i32(<8 x i32> %194), !dbg !28
  %196 = icmp eq i64 %108, %6, !dbg !28
  br i1 %196, label %208, label %197, !dbg !28

197:                                              ; preds = %103, %187
  %198 = phi i64 [ 0, %103 ], [ %108, %187 ]
  %199 = phi i32 [ 0, %103 ], [ %195, %187 ]
  br label %212, !dbg !28

200:                                              ; preds = %98, %200
  %201 = phi i64 [ %206, %200 ], [ %99, %98 ]
  %202 = phi i32 [ %205, %200 ], [ %100, %98 ]
  %203 = getelementptr inbounds i32, i32* %5, i64 %201, !dbg !22
  %204 = load i32, i32* %203, align 4, !dbg !22, !tbaa !13
  %205 = add nsw i32 %204, %202, !dbg !23
  %206 = add nuw nsw i64 %201, 1, !dbg !21
  %207 = icmp eq i64 %206, %6, !dbg !17
  br i1 %207, label %101, label %200, !dbg !18, !llvm.loop !35

208:                                              ; preds = %212, %187, %1, %101
  %209 = phi i32 [ %102, %101 ], [ 0, %1 ], [ %102, %187 ], [ %102, %212 ]
  %210 = phi i32 [ 0, %101 ], [ 0, %1 ], [ %195, %187 ], [ %217, %212 ], !dbg !37
  store i32 %209, i32* %0, align 4, !dbg !38, !tbaa !13
  %211 = getelementptr inbounds i32, i32* %0, i64 1, !dbg !39
  store i32 %210, i32* %211, align 4, !dbg !40, !tbaa !13
  ret void, !dbg !41

212:                                              ; preds = %197, %212
  %213 = phi i64 [ %218, %212 ], [ %198, %197 ]
  %214 = phi i32 [ %217, %212 ], [ %199, %197 ]
  %215 = getelementptr inbounds i32, i32* %104, i64 %213, !dbg !31
  %216 = load i32, i32* %215, align 4, !dbg !31, !tbaa !13
  %217 = add nsw i32 %216, %214, !dbg !32
  %218 = add nuw nsw i64 %213, 1, !dbg !30
  %219 = icmp eq i64 %218, %105, !dbg !29
  br i1 %219, label %208, label %212, !dbg !28, !llvm.loop !42
}

; Function Attrs: nofree nosync nounwind readnone willreturn
declare i32 @llvm.vector.reduce.add.v8i32(<8 x i32>) #1

attributes #0 = { mustprogress nofree norecurse nosync nounwind uwtable "frame-pointer"="none" "min-legal-vector-width"="0" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+avx,+avx2,+crc32,+cx8,+fxsr,+mmx,+popcnt,+sse,+sse2,+sse3,+sse4.1,+sse4.2,+ssse3,+x87,+xsave" "tune-cpu"="generic" }
attributes #1 = { nofree nosync nounwind readnone willreturn }

!llvm.dbg.cu = !{!0}
!llvm.module.flags = !{!2, !3, !4, !5, !6, !7}
!llvm.ident = !{!8}

!0 = distinct !DICompileUnit(language: DW_LANG_C_plus_plus_14, file: !1, producer: "Debian clang version 14.0.6", isOptimized: true, runtimeVersion: 0, emissionKind: LineTablesOnly, splitDebugInlining: false, nameTableKind: None)
!1 = !DIFile(filename: "/workspace/eval/expression_study/results_integer_reduction_rev5/miniAero_setupCommunication_independent_integer_reductions/candidate/kernel.cpp", directory: "/workspace/eval/expression_study/results_integer_reduction_rev5/miniAero_setupCommunication_independent_integer_reductions/candidate", checksumkind: CSK_MD5, checksum: "9723a924a06805a7412a1fee02e860e2")
!2 = !{i32 7, !"Dwarf Version", i32 5}
!3 = !{i32 2, !"Debug Info Version", i32 3}
!4 = !{i32 1, !"wchar_size", i32 4}
!5 = !{i32 7, !"PIC Level", i32 2}
!6 = !{i32 7, !"PIE Level", i32 2}
!7 = !{i32 7, !"uwtable", i32 1}
!8 = !{!"Debian clang version 14.0.6"}
!9 = distinct !DISubprogram(name: "kernel", scope: !10, file: !10, line: 4, type: !11, scopeLine: 4, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, retainedNodes: !12)
!10 = !DIFile(filename: "kernel.cpp", directory: "/workspace/eval/expression_study/results_integer_reduction_rev5/miniAero_setupCommunication_independent_integer_reductions/candidate", checksumkind: CSK_MD5, checksum: "9723a924a06805a7412a1fee02e860e2")
!11 = !DISubroutineType(types: !12)
!12 = !{}
!13 = !{!14, !14, i64 0}
!14 = !{!"int", !15, i64 0}
!15 = !{!"omnipotent char", !16, i64 0}
!16 = !{!"Simple C++ TBAA"}
!17 = !DILocation(line: 7, column: 15, scope: !9)
!18 = !DILocation(line: 7, column: 1, scope: !9)
!19 = !{!20, !20, i64 0}
!20 = !{!"any pointer", !15, i64 0}
!21 = !DILocation(line: 7, column: 28, scope: !9)
!22 = !DILocation(line: 8, column: 22, scope: !9)
!23 = !DILocation(line: 8, column: 19, scope: !9)
!24 = distinct !{!24, !18, !25, !26, !27}
!25 = !DILocation(line: 9, column: 1, scope: !9)
!26 = !{!"llvm.loop.mustprogress"}
!27 = !{!"llvm.loop.isvectorized", i32 1}
!28 = !DILocation(line: 10, column: 1, scope: !9)
!29 = !DILocation(line: 10, column: 15, scope: !9)
!30 = !DILocation(line: 10, column: 28, scope: !9)
!31 = !DILocation(line: 11, column: 22, scope: !9)
!32 = !DILocation(line: 11, column: 19, scope: !9)
!33 = distinct !{!33, !28, !34, !26, !27}
!34 = !DILocation(line: 12, column: 1, scope: !9)
!35 = distinct !{!35, !18, !25, !26, !36, !27}
!36 = !{!"llvm.loop.unroll.runtime.disable"}
!37 = !DILocation(line: 0, scope: !9)
!38 = !DILocation(line: 13, column: 15, scope: !9)
!39 = !DILocation(line: 14, column: 3, scope: !9)
!40 = !DILocation(line: 14, column: 15, scope: !9)
!41 = !DILocation(line: 15, column: 1, scope: !9)
!42 = distinct !{!42, !28, !34, !26, !36, !27}
